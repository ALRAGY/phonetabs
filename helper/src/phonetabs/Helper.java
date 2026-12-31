package phonetabs;

import android.content.Context;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.res.Configuration;
import android.content.res.Resources;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.drawable.Drawable;
import android.os.Looper;
import android.util.Base64;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.PrintStream;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Runs on the phone through app_process (nothing is installed) and prints one
 * JSON object per line.
 *
 *   list LANGUAGE     every launchable app: package, label (also in English and LANGUAGE), category, update time
 *   icons SIZE PKG... the real launcher icon of each package, as a base64 PNG
 */
public final class Helper {

    public static void main(String[] args) {
        PrintStream out = new PrintStream(new java.io.FileOutputStream(java.io.FileDescriptor.out), false);
        int code = 0;
        try {
            Looper.prepareMainLooper();
            Class<?> at = Class.forName("android.app.ActivityThread");
            Object thread = at.getMethod("systemMain").invoke(null);
            Context context = (Context) at.getMethod("getSystemContext").invoke(thread);
            PackageManager pm = context.getPackageManager();
            if (args.length == 2 && args[0].equals("list")) {
                list(pm, out, Locale.forLanguageTag(args[1]));
            } else if (args.length > 2 && args[0].equals("icons")) {
                icons(pm, out, args);
            } else {
                System.err.println("usage: list LANGUAGE | icons SIZE PKG...");
                code = 2;
            }
        } catch (Throwable t) {
            t.printStackTrace();
            code = 1;
        }
        out.flush();
        System.exit(code);
    }

    private static void list(PackageManager pm, PrintStream out, Locale local) throws Exception {
        Intent intent = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        Map<String, ResolveInfo> apps = new LinkedHashMap<>();
        for (ResolveInfo info : pm.queryIntentActivities(intent, 0)) {
            if (!apps.containsKey(info.activityInfo.packageName)) {
                apps.put(info.activityInfo.packageName, info);
            }
        }
        for (Map.Entry<String, ResolveInfo> entry : apps.entrySet()) {
            String pkg = entry.getKey();
            ResolveInfo info = entry.getValue();
            ApplicationInfo app = info.activityInfo.applicationInfo;
            JSONObject o = new JSONObject();
            o.put("pkg", pkg);
            CharSequence label = info.loadLabel(pm);
            o.put("label", label == null ? pkg : label.toString().trim());
            o.put("label_en", labelIn(Locale.ENGLISH, pm, info));
            o.put("label_local", labelIn(local, pm, info));
            o.put("category", app.category);
            o.put("system", (app.flags & ApplicationInfo.FLAG_SYSTEM) != 0);
            try {
                PackageInfo pi = pm.getPackageInfo(pkg, 0);
                o.put("updated", pi.lastUpdateTime);
            } catch (PackageManager.NameNotFoundException e) {
                o.put("updated", 0);
            }
            out.println(o);
        }
    }

    private static String labelIn(Locale locale, PackageManager pm, ResolveInfo info) {
        try {
            int id = info.activityInfo.labelRes != 0 ? info.activityInfo.labelRes : info.activityInfo.applicationInfo.labelRes;
            if (id == 0) {
                return "";
            }
            Resources res = pm.getResourcesForApplication(info.activityInfo.applicationInfo);
            Configuration config = new Configuration(res.getConfiguration());
            config.setLocale(locale);
            Resources localized = new Resources(res.getAssets(), res.getDisplayMetrics(), config);
            return localized.getString(id).trim();
        } catch (Throwable t) {
            return "";
        }
    }

    private static void icons(PackageManager pm, PrintStream out, String[] args) throws Exception {
        int size = Integer.parseInt(args[1]);
        for (int i = 2; i < args.length; ++i) {
            JSONObject o = new JSONObject();
            o.put("pkg", args[i]);
            try {
                Intent launch = pm.getLaunchIntentForPackage(args[i]);
                Drawable d = launch != null ? pm.getActivityIcon(launch) : pm.getApplicationIcon(args[i]);
                Bitmap bitmap = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888);
                d.setBounds(0, 0, size, size);
                d.draw(new Canvas(bitmap));
                ByteArrayOutputStream png = new ByteArrayOutputStream();
                bitmap.compress(Bitmap.CompressFormat.PNG, 100, png);
                bitmap.recycle();
                o.put("png", Base64.encodeToString(png.toByteArray(), Base64.NO_WRAP));
            } catch (Throwable t) {
                o.put("error", t.toString());
            }
            out.println(o);
            out.flush();
        }
    }
}
