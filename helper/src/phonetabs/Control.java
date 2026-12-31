package phonetabs;

import android.app.KeyguardManager;
import android.content.Context;
import android.content.ContextWrapper;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.media.AudioManager;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.util.Base64;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.lang.reflect.Method;

/**
 * The controls that no shell command offers. Stays running while the computer
 * keeps its input open, because the flashlight goes off with the process that
 * switched it on. Reads one command per line and answers "ok" or "error ...";
 * "torch on|off" lines also report changes made on the phone itself.
 *
 *   torch on|off
 *   ringer 0|1|2            silent, vibrate, sound
 *   dismiss USER PKG KEY    removes a notification, as swiping it away does
 *   type N DISPLAY BASE64   writes into the focused field if the phone is locked;
 *                           answers "typed N yes|failed", or "typed N open" when it is
 *                           not locked and the clipboard can do it better
 */
public final class Control {

    private static String torchCamera;
    private static Typing typing;

    /** Android checks that the package named by a caller belongs to its user id. */
    private static final class ShellContext extends ContextWrapper {
        ShellContext(Context base) {
            super(base);
        }

        @Override
        public String getPackageName() {
            return "com.android.shell";
        }

        @Override
        public String getOpPackageName() {
            return "com.android.shell";
        }

        @Override
        public Context getApplicationContext() {
            return this;
        }
    }

    public static void main(String[] args) throws Exception {
        Looper.prepareMainLooper();
        Class<?> at = Class.forName("android.app.ActivityThread");
        Object thread = at.getMethod("systemMain").invoke(null);
        final Context context = new ShellContext((Context) at.getMethod("getSystemContext").invoke(thread));
        final CameraManager cameras = context.getSystemService(CameraManager.class);
        try {
            for (String id : cameras.getCameraIdList()) {
                if (Boolean.TRUE.equals(cameras.getCameraCharacteristics(id).get(CameraCharacteristics.FLASH_INFO_AVAILABLE))) {
                    torchCamera = id;
                    break;
                }
            }
            cameras.registerTorchCallback(new CameraManager.TorchCallback() {
                @Override
                public void onTorchModeChanged(String id, boolean enabled) {
                    if (id.equals(torchCamera)) {
                        say("torch " + (enabled ? "on" : "off"));
                    }
                }
            }, new Handler(Looper.getMainLooper()));
        } catch (Throwable t) {
            say("torch none");
        }
        new Thread(() -> {
            try (BufferedReader in = new BufferedReader(new InputStreamReader(System.in))) {
                String line;
                while ((line = in.readLine()) != null) {
                    try {
                        run(context, cameras, line.trim());
                        say("ok");
                    } catch (Throwable t) {
                        Throwable cause = t.getCause() != null ? t.getCause() : t;
                        say("error " + String.valueOf(cause).replace('\n', ' '));
                    }
                }
            } catch (Exception e) {
                // the computer has gone
            }
            if (typing != null) {
                typing.close();
            }
            System.exit(0);
        }).start();
        Looper.loop();
    }

    private static synchronized void say(String line) {
        System.out.println(line);
        System.out.flush();
    }

    private static void run(Context context, CameraManager cameras, String line) throws Exception {
        String[] words = line.split(" ", 4);
        switch (words[0]) {
            case "torch":
                cameras.setTorchMode(torchCamera, words[1].equals("on"));
                break;
            case "ringer":
                context.getSystemService(AudioManager.class).setRingerMode(Integer.parseInt(words[1]));
                break;
            case "dismiss":
                dismiss(Integer.parseInt(words[1]), words[2], words[3]);
                break;
            case "type":
                say("typed " + words[1] + " " + type(context, Integer.parseInt(words[2]), words[3]));
                break;
            default:
                throw new IllegalArgumentException(line);
        }
    }

    private static String type(Context context, int display, String encoded) {
        try {
            if (!context.getSystemService(KeyguardManager.class).isDeviceLocked()) {
                return "open";
            }
            if (typing == null) {
                typing = new Typing(context);
            }
            return typing.type(display, new String(Base64.decode(encoded, Base64.DEFAULT), "UTF-8")) ? "yes" : "failed";
        } catch (Throwable t) {
            say("error type " + String.valueOf(t.getCause() != null ? t.getCause() : t).replace('\n', ' '));
            return "failed";
        }
    }

    private static void dismiss(int user, String pkg, String key) throws Exception {
        IBinder binder = (IBinder) Class.forName("android.os.ServiceManager").getMethod("getService", String.class)
                .invoke(null, "statusbar");
        Object bar = Class.forName("com.android.internal.statusbar.IStatusBarService$Stub")
                .getMethod("asInterface", IBinder.class).invoke(null, binder);
        for (Method method : bar.getClass().getMethods()) {
            if (!method.getName().equals("onNotificationClear")) {
                continue;
            }
            // (pkg, user, key, surface, sentiment, visibility), with small
            // differences between Android versions: fill in by type.
            Class<?>[] types = method.getParameterTypes();
            Object[] values = new Object[types.length];
            int strings = 0;
            int ints = 0;
            for (int i = 0; i < types.length; ++i) {
                if (types[i] == String.class) {
                    values[i] = strings++ == 0 ? pkg : key;
                } else if (types[i] == int.class) {
                    values[i] = ints++ == 0 ? user : ints == 2 ? 3 /* shade */ : 1 /* neutral */;
                } else if (types[i].getSimpleName().equals("NotificationVisibility")) {
                    values[i] = types[i].getMethod("obtain", String.class, int.class, int.class, boolean.class)
                            .invoke(null, key, 0, 1, true);
                }
            }
            if (strings == 2 && ints >= 1) {
                method.invoke(bar, values);
                return;
            }
        }
        throw new NoSuchMethodException("onNotificationClear");
    }
}
