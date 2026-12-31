package phonetabs;

/**
 * Starts the scrcpy server with the options of the PHONETABS_ARGS variable.
 *
 * Samsung's video encoder copies the command line of the process into a fixed
 * buffer and aborts ("stack corruption detected") when it is long, so the
 * options must not be on the command line.
 */
public final class Stream {
    public static void main(String[] args) throws Exception {
        String[] options = System.getenv("PHONETABS_ARGS").split(" ");
        Class.forName("com.genymobile.scrcpy.Server").getMethod("main", String[].class).invoke(null, (Object) options);
    }
}
