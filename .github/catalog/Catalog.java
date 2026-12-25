package org.androbolic.catalog;

import android.app.Activity;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.graphics.Canvas;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.Log;
import android.view.WindowManager;
import android.widget.TextView;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.security.MessageDigest;
import java.util.zip.CRC32;

/** Disposable, offline test app. All files are private to this package. */
public final class Catalog extends Activity {
    private static final long PROCESS = System.nanoTime();
    private static final String TAG = "AndroCatalog";
    private File source, copy;
    private String nonce, mode, query;
    private long started;

    private String asset(String name) throws Exception {
        BufferedReader in = new BufferedReader(new InputStreamReader(getAssets().open(name), "US-ASCII"));
        try {
            return in.readLine();
        } finally {
            in.close();
        }
    }

    private static void writeNew(InputStream input, File file) throws Exception {
        try {
            if (!file.createNewFile()) throw new IllegalStateException();
            FileOutputStream out = new FileOutputStream(file);
            try {
                byte[] buffer = new byte[16384];
                int n;
                while ((n = input.read(buffer)) != -1) out.write(buffer, 0, n);
                out.getFD().sync();
            } finally {
                out.close();
            }
        } finally {
            input.close();
        }
    }

    private String sourceHash() throws Exception {
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        FileInputStream in = new FileInputStream(source);
        try {
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) != -1) sha.update(buf, 0, n);
        } finally {
            in.close();
        }
        StringBuilder text = new StringBuilder();
        for (byte b : sha.digest()) text.append(Integer.toHexString(256 + (b & 255)).substring(1));
        return text.toString();
    }

    private void configure() throws Exception {
        long start = SystemClock.elapsedRealtime();
        if ("prepare".equals(mode)) {
            writeNew(getAssets().open("media.db"), source);
        } else if ("enable".equals(mode)) {
            writeNew(new FileInputStream(source), copy);
            SQLiteDatabase db = SQLiteDatabase.openDatabase(copy.getPath(), null,
                    SQLiteDatabase.OPEN_READWRITE | SQLiteDatabase.NO_LOCALIZED_COLLATORS);
            try {
                db.execSQL(asset("index.txt"));
            } finally {
                db.close();
            }
        } else if ("restore".equals(mode)) {
            for (String suffix : new String[]{"", "-journal", "-wal", "-shm"}) {
                File temp = new File(getFilesDir(), "indexed.db" + suffix);
                if (temp.exists() && !temp.delete()) throw new IllegalStateException();
            }
        } else {
            throw new IllegalArgumentException();
        }
        long duration = SystemClock.elapsedRealtime() - start;
        if (copy.exists() != "enable".equals(mode)) throw new IllegalStateException();
        long extra = copy.length();
        for (String suffix : new String[]{"-journal", "-wal", "-shm"}) {
            File temp = new File(getFilesDir(), "indexed.db" + suffix);
            if (temp.exists() && !copy.exists()) throw new IllegalStateException();
            extra += temp.length();
        }
        Log.i(TAG, nonce + " " + mode + " " + sourceHash() + " " + extra + " " + duration);
    }

    private String shelves(SQLiteDatabase db, int first) {
        StringBuilder items = new StringBuilder();
        for (int shelf = first; shelf < first + 6; shelf++) {
            Cursor rows = db.rawQuery(query, new String[]{Integer.toString(shelf)});
            try {
                if (rows.getCount() != 8) throw new IllegalStateException();
                while (rows.moveToNext()) {
                    items.append(rows.getInt(0)).append(' ').append(rows.getString(1)).append('\n');
                }
            } finally {
                rows.close();
            }
        }
        return items.toString();
    }

    private void measure() throws Exception {
        final boolean indexed = "indexed".equals(mode);
        if (copy.exists() != indexed) throw new IllegalStateException();
        query = asset("query.txt");
        final SQLiteDatabase db = SQLiteDatabase.openDatabase((indexed ? copy : source).getPath(), null,
                SQLiteDatabase.OPEN_READONLY | SQLiteDatabase.NO_LOCALIZED_COLLATORS);
        final String home = shelves(db, 0);
        TextView list = new TextView(this) {
            private boolean drawn;
            @Override protected void onDraw(Canvas canvas) {
                super.onDraw(canvas);
                if (drawn) return;
                drawn = true;
                final long draw = (System.nanoTime() - started) / 1000;
                post(new Runnable() {
                    public void run() {
                        String message;
                        try {
                            long begin = System.nanoTime();
                            String next = shelves(db, 6);
                            long task = (System.nanoTime() - begin) / 1000;
                            CRC32 crc = new CRC32();
                            crc.update((home + next).getBytes());
                            setText(next);
                            message = nonce + " " + mode + " " + draw + " " + task + " " + PROCESS + " " + crc.getValue();
                        } finally {
                            db.close();
                        }
                        Log.i(TAG, message);
                    }
                });
            }
        };
        list.setText(home);
        setContentView(list);
    }

    @Override public void onCreate(Bundle state) {
        started = System.nanoTime();
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        nonce = getIntent().getStringExtra("nonce");
        mode = getIntent().getStringExtra("mode");
        if (nonce == null || !nonce.matches("[0-9a-f]{32}")) {
            finish();
            return;
        }
        source = new File(getFilesDir(), "source.db");
        copy = new File(getFilesDir(), "indexed.db");
        try {
            if ("plain".equals(mode) || "indexed".equals(mode)) {
                measure();
            } else {
                TextView status = new TextView(this);
                status.setText("Preparing offline media library");
                setContentView(status);
                status.post(new Runnable() {
                    public void run() {
                        try {
                            configure();
                        } catch (Exception failure) {
                            Log.i(TAG, nonce + " failed " + failure.getClass().getSimpleName());
                        }
                    }
                });
            }
        } catch (Exception failure) {
            Log.i(TAG, nonce + " failed " + failure.getClass().getSimpleName());
            finish();
        }
    }
}
