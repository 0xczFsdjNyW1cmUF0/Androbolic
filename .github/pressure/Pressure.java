package org.androbolic.acceptance;

import android.app.*;
import android.content.Intent;
import android.os.*;
import android.util.Log;
import java.io.IOException;
import java.util.Random;
import java.util.zip.CRC32;

/** Disposable AVD only. Provides competition for resources, never a timing target. */
public final class Pressure extends Activity {
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        String run = getIntent().getStringExtra("run");
        int mb = getIntent().getIntExtra("mb", -1);
        boolean cpu = getIntent().getBooleanExtra("cpu", false);
        boolean stream = getIntent().getBooleanExtra("stream", false);
        if ((Build.HARDWARE.startsWith("ranchu") || Build.HARDWARE.startsWith("goldfish"))
                && run != null && run.matches("[0-9a-f]{32}") && mb >= 0
                && (!stream || cpu && mb >= 64 && (Build.VERSION.SDK_INT == 25 || Build.VERSION.SDK_INT == 34))
                && mb <= ((!cpu || stream) && Build.VERSION.SDK_INT == 34 ? 1024 : 768)) {
            if (Build.VERSION.SDK_INT == 34 && getIntent().getBooleanExtra("note_op", false)) {
                // Establish an explicit history entry for this package only, without setting a mode.
                getSystemService(AppOpsManager.class).noteOpNoThrow("android:run_any_in_background",
                        android.os.Process.myUid(), getPackageName(), null, "Disposable AVD rehearsal");
            }
            startService(new Intent(this, Load.class).putExtra("run", run)
                    .putExtra("mb", mb).putExtra("cpu", cpu).putExtra("stream", stream));
        }
        finish();
    }

    public static final class Load extends Service {
        private volatile boolean active;
        private volatile long check;
        // A 32-bit process may not have one contiguous address range for the whole load.
        private final java.util.List<MemoryFile> chunks = new java.util.ArrayList<>();

        @Override public IBinder onBind(Intent intent) { return null; }

        @Override public int onStartCommand(Intent intent, int flags, int id) {
            if (active) return START_NOT_STICKY;
            Notification.Builder builder;
            if (Build.VERSION.SDK_INT >= 26) {
                getSystemService(NotificationManager.class).createNotificationChannel(
                        new NotificationChannel("lab", "AVD test", NotificationManager.IMPORTANCE_LOW));
                builder = new Notification.Builder(this, "lab");
            } else {
                builder = new Notification.Builder(this);
            }
            startForeground(1, builder.setSmallIcon(android.R.drawable.ic_dialog_info)
                    .setContentTitle("Disposable emulator load").build());
            active = true;
            new Thread(() -> runLoad(intent)).start();
            return START_NOT_STICKY;
        }

        // Each thread walks a disjoint stripe of the allocation. A reported round means
        // every byte has been read again, including a potentially shorter last chunk.
        private final class Reader extends Thread {
            private final int lane;
            private final long deadline;
            private volatile long rounds;

            Reader(int lane, long deadline) {
                this.lane = lane;
                this.deadline = deadline;
            }

            @Override public void run() {
                byte[] block = new byte[65536];
                CRC32 crc = new CRC32();
                try {
                    while (active && SystemClock.elapsedRealtime() < deadline) {
                        for (int i = lane; i < chunks.size(); i += 4) {
                            MemoryFile pages = chunks.get(i);
                            for (int offset = 0; offset < pages.length(); offset += block.length) {
                                if (!active || SystemClock.elapsedRealtime() >= deadline) return;
                                if (pages.readBytes(block, offset, 0, block.length) != block.length)
                                    throw new IOException("Incomplete read");
                                crc.update(block);
                            }
                        }
                        check = crc.getValue();
                        ++rounds;
                    }
                } catch (IOException e) {
                    active = false;
                    Log.e("LabLoad", "Read failed");
                }
            }
        }

        private void runLoad(Intent intent) {
            String run = intent.getStringExtra("run");
            int mb = intent.getIntExtra("mb", 0);
            long deadline = SystemClock.elapsedRealtime() + 600000;
            boolean stream = intent.getBooleanExtra("stream", false);
            Reader[] readers = new Reader[stream ? 4 : 0];
            try {
                byte[] block = new byte[65536];
                Random random = new Random(45);
                for (int left = mb; active && left > 0; left -= 16) {
                    int size = Math.min(16, left);
                    MemoryFile pages = new MemoryFile("load", size << 20);
                    chunks.add(pages);
                    for (int i = 0; active && i < size * 16; ++i) {
                        random.nextBytes(block);
                        pages.writeBytes(block, 0, i * block.length, block.length);
                    }
                }
                if (stream) {
                    if (!active || chunks.size() < readers.length) return;
                    for (int i = 0; i < readers.length; ++i) {
                        readers[i] = new Reader(i, deadline);
                        readers[i].start();
                    }
                } else if (intent.getBooleanExtra("cpu", false)) {
                    for (int i = 0; i < 4; ++i) new Thread(() -> {
                        CRC32 crc = new CRC32();
                        while (active && SystemClock.elapsedRealtime() < deadline) {
                            crc.update(block);
                            check = crc.getValue();
                        }
                    }).start();
                }
                while (active && SystemClock.elapsedRealtime() < deadline) {
                    StringBuilder progress = new StringBuilder();
                    boolean ready = true;
                    for (Reader reader : readers) {
                        long rounds = reader.rounds;
                        if (rounds == 0) ready = false;
                        progress.append(' ').append(rounds);
                    }
                    if (ready) {
                        Log.i("LabLoad", run + " " + android.os.Process.myPid() + " " + mb + " "
                                + SystemClock.elapsedRealtime() + " " + android.os.Process.getElapsedCpuTime()
                                + (stream ? " stream" + progress : ""));
                    }
                    SystemClock.sleep(750);
                }
            } catch (IOException e) {
                Log.e("LabLoad", "Allocation failed");
            } finally {
                active = false;
                boolean interrupted = false;
                for (Reader reader : readers) {
                    while (reader != null && reader.isAlive()) {
                        try { reader.join(); }
                        catch (InterruptedException e) { interrupted = true; }
                    }
                }
                for (MemoryFile pages : chunks) pages.close();
                if (interrupted) Thread.currentThread().interrupt();
                stopSelf();
            }
        }

        @Override public void onDestroy() {
            active = false;
            super.onDestroy();
        }
    }
}
