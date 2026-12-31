package phonetabs;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.UiAutomation;
import android.content.Context;
import android.os.Bundle;
import android.os.HandlerThread;
import android.os.Looper;
import android.util.SparseArray;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;

import java.lang.reflect.Constructor;
import java.util.List;

/**
 * Writes into the focused text field without the clipboard, which Android keeps
 * from every app while the phone is locked. Connected only while it is in use,
 * because apps do extra work as long as somebody listens this way.
 */
final class Typing {

    private static final int DONT_SUPPRESS_ACCESSIBILITY_SERVICES = 1;
    private static final long IDLE_MS = 20_000;

    private final Context context;
    private UiAutomation automation;
    private long lastUse;

    Typing(Context context) {
        this.context = context;
        Thread closer = new Thread(() -> {
            while (true) {
                try {
                    Thread.sleep(IDLE_MS / 4);
                } catch (InterruptedException e) {
                    return;
                }
                closeWhenIdle();
            }
        });
        closer.setDaemon(true);
        closer.start();
    }

    /** Whether the text is in the field now. */
    synchronized boolean type(int display, String text) throws Exception {
        connect();
        AccessibilityNodeInfo field = focusedField(display);
        if (field == null) {
            return false;
        }
        CharSequence before = field.isShowingHintText() || field.getText() == null ? "" : field.getText();
        int start = field.getTextSelectionStart();
        int end = field.getTextSelectionEnd();
        if (start < 0 || end < 0 || Math.max(start, end) > before.length()) {
            start = end = before.length();
        }
        int from = Math.min(start, end);
        String after = before.subSequence(0, from) + text + before.subSequence(Math.max(start, end), before.length());
        Bundle arguments = new Bundle();
        arguments.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, after);
        if (!field.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, arguments)) {
            return false;
        }
        Bundle cursor = new Bundle();
        cursor.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_START_INT, from + text.length());
        cursor.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_END_INT, from + text.length());
        field.performAction(AccessibilityNodeInfo.ACTION_SET_SELECTION, cursor);
        return true;
    }

    private AccessibilityNodeInfo focusedField(int display) {
        SparseArray<List<AccessibilityWindowInfo>> all = automation.getWindowsOnAllDisplays();
        List<AccessibilityWindowInfo> windows = all.get(display);
        if (windows == null) {
            return null;
        }
        for (AccessibilityWindowInfo window : windows) {
            AccessibilityNodeInfo root = window.getRoot();
            AccessibilityNodeInfo field = root == null ? null : root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
            // The text of a password field is not told, so nothing can be added to it.
            if (field != null && field.refresh() && field.isEditable() && !field.isPassword()) {
                return field;
            }
        }
        return null;
    }

    private void connect() throws Exception {
        lastUse = System.currentTimeMillis();
        if (automation != null) {
            return;
        }
        HandlerThread thread = new HandlerThread("typing");
        thread.start();
        Class<?> connectionType = Class.forName("android.app.IUiAutomationConnection");
        Object connection = Class.forName("android.app.UiAutomationConnection").getConstructor().newInstance();
        Constructor<UiAutomation> constructor = UiAutomation.class.getDeclaredConstructor(Looper.class, connectionType);
        constructor.setAccessible(true);
        UiAutomation created = constructor.newInstance(thread.getLooper(), connection);
        UiAutomation.class.getMethod("connect", int.class).invoke(created, DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
        AccessibilityServiceInfo info = created.getServiceInfo();
        info.flags |= AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS;
        created.setServiceInfo(info);
        automation = created;
        Thread.sleep(150); // the list of windows arrives a moment later
    }

    private synchronized void closeWhenIdle() {
        if (automation != null && System.currentTimeMillis() - lastUse > IDLE_MS) {
            close();
        }
    }

    synchronized void close() {
        if (automation != null) {
            try {
                UiAutomation.class.getMethod("disconnect").invoke(automation);
            } catch (Exception e) {
                // it ends with this process
            }
            automation = null;
        }
    }
}
