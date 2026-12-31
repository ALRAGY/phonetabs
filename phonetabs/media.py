"""Decoding the phone's picture and sound with GStreamer."""

import logging
import threading

from gi.repository import Gdk, GLib, Gst

log = logging.getLogger(__name__)

# The first one that is installed. avdec_h264 is the usual one; the others stand in
# for it where the patents on H.264 keep it out, or are part of the system.
_DECODERS = (
    ("avdec_h264", "avdec_h264 max-threads=1 output-corrupt=false"),
    ("openh264dec", "openh264dec"),
    ("vtdec", "vtdec"),
    ("d3d11h264dec", "d3d11h264dec"),
    ("vah264dec", "vah264dec"),
)
# Live input makes the decoder work frame by frame instead of queueing several.
# A still app sends no further frames, so a queued one would never be shown.
_VIDEO = (
    "appsrc name=src is-live=true format=time max-bytes=0 "
    "caps=video/x-h264,stream-format=byte-stream,alignment=au "
    "! h264parse ! {decoder} ! videoconvert n-threads=2 ! {sink}"
)
_GTK_SINK = "gtk4paintablesink name=sink sync=false"
_APP_SINK = "video/x-raw,format=RGBA ! appsink name=sink sync=false max-buffers=1 drop=true emit-signals=true"
_AUDIO = (
    "appsrc name=src is-live=true format=time do-timestamp=true max-bytes=0 "
    "caps=audio/x-opus,rate=48000,channels=2,channel-mapping-family=0 "
    "! opusdec ! audioconvert ! audioresample "
    # Drop old sound rather than fall behind the picture.
    "! queue leaky=downstream max-size-time=150000000 max-size-buffers=0 max-size-bytes=0 "
    "! autoaudiosink name=sink sync=false"
)


class _Player:
    def __init__(self, description, on_error, play=True):
        self._pipeline = Gst.parse_launch(description)
        self._source = self._pipeline.get_by_name("src")
        self._on_error = on_error
        self._bus = self._pipeline.get_bus()
        self._bus.add_signal_watch()
        self._watch = self._bus.connect("message::error", self._failed)
        if play:
            self._pipeline.set_state(Gst.State.PLAYING)

    def push(self, data, pts_us):
        """Called from the thread that reads the phone's stream."""
        source = self._source
        if source is None:
            return
        buffer = Gst.Buffer.new_wrapped(data)
        buffer.pts = pts_us * 1000
        source.emit("push-buffer", buffer)

    def _failed(self, _bus, message):
        error, detail = message.parse_error()
        log.error("%s (%s)", error.message, detail)
        self._on_error(error.message)

    def stop(self):
        if self._pipeline is None:
            return
        self._bus.disconnect(self._watch)
        self._bus.remove_signal_watch()
        self._pipeline.set_state(Gst.State.NULL)
        self._pipeline = self._source = self._bus = self._on_error = None


def _exists(name):
    return Gst.ElementFactory.find(name) is not None


def _decoder():
    return next((description for name, description in _DECODERS if _exists(name)), None)


class VideoPlayer(_Player):
    """Shows the picture through show(paintable), which is called again for every
    frame when the sink that draws by itself is not installed."""

    def __init__(self, show, on_error):
        self._show = show
        self._texture = None
        self._lock = threading.Lock()
        own_sink = _exists("gtk4paintablesink")
        super().__init__(_VIDEO.format(decoder=_decoder(), sink=_GTK_SINK if own_sink else _APP_SINK), on_error,
                         play=False)
        sink = self._pipeline.get_by_name("sink")
        if own_sink:
            show(sink.props.paintable)
        else:
            sink.connect("new-sample", self._on_sample)
        self._pipeline.set_state(Gst.State.PLAYING)

    def _on_sample(self, sink):
        sample = sink.emit("pull-sample")
        info = sample.get_caps().get_structure(0)
        width, height = info.get_value("width"), info.get_value("height")
        buffer = sample.get_buffer()
        data = GLib.Bytes.new(buffer.extract_dup(0, buffer.get_size()))
        texture = Gdk.MemoryTexture.new(width, height, Gdk.MemoryFormat.R8G8B8A8, data, width * 4)
        # When drawing falls behind, only the newest frame counts.
        with self._lock:
            waiting, self._texture = self._texture, texture
        if waiting is None:
            GLib.idle_add(self._draw, priority=GLib.PRIORITY_DEFAULT)
        return Gst.FlowReturn.OK

    def _draw(self):
        with self._lock:
            texture, self._texture = self._texture, None
        if self._show:
            self._show(texture)
        return GLib.SOURCE_REMOVE

    def stop(self):
        super().stop()
        if self._show:
            self._show(None)
            self._show = None


class AudioPlayer(_Player):
    def __init__(self, on_error):
        super().__init__(_AUDIO, on_error)


def missing_elements():
    names = ("appsrc", "h264parse", "videoconvert", "opusdec", "audioconvert", "audioresample", "autoaudiosink")
    missing = [name for name in names if not _exists(name)]
    return missing + ([] if _decoder() else ["avdec_h264"])
