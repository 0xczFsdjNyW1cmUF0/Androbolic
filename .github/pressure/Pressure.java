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
        boolean paced = getIntent().getBooleanExtra("paced", false);
        if ((Build.HARDWARE.startsWith("ranchu") || Build.HARDWARE.startsWith("goldfish"))
                && run != null && run.matches("[0-9a-f]{32}") && mb >= 0
                && (!paced || cpu && !stream && mb > 0 && Build.VERSION.SDK_INT == 34)
                && (!stream || cpu && mb >= 64 && (Build.VERSION.SDK_INT == 25 || Build.VERSION.SDK_INT == 34))
                && mb <= ((!cpu || stream) && Build.VERSION.SDK_INT == 34 ? 1024 : 768)) {
            if (Build.VERSION.SDK_INT == 34 && getIntent().getBooleanExtra("note_op", false)) {
                // Establish an explicit history entry for this package only, without setting a mode.
                getSystemService(AppOpsManager.class).noteOpNoThrow("android:run_any_in_background",
                        android.os.Process.myUid(), getPackageName(), null, "Disposable AVD rehearsal");
            }
            startService(new Intent(this, Load.class).putExtra("run", run)
                    .putExtra("mb", mb).putExtra("cpu", cpu)
                    .putExtra("stream", stream).putExtra("paced", paced));
        }
        finish();
    }

    // Never advertise a new measurement until both counters advance. The host
    // still requires two distinct signals in each window and a fresh final one.
    static final class ReaderPulse {
        private long elapsed = -300, cpu = -1, blocks = 0;

        boolean publish(long now, long used, long count) throws IOException {
            if (now < elapsed || used < cpu || count < blocks)
                throw new IOException("Regressing reader counter");
            if (now - elapsed < 300 || used == cpu || count == blocks) return false;
            elapsed = now;
            cpu = used;
            blocks = count;
            return true;
        }
    }

    // The test service owns the entire allocation. Mix a page of structured
    // records with 60 KiB of random payload, always using the same layout.
    static final class PacedBlock {
        // Every fourth read walks the entire allocation. The other three
        // revisit the first quarter, modelling a frequently consulted cache.
        static int position(long completed, int totalBlocks) {
            long group = completed / 4;
            int lane = (int) (completed % 4);
            return lane == 0 ? (int) (group % totalBlocks)
                    : (int) ((group * 3 + lane - 1) % (totalBlocks / 4));
        }

        static void fillHeader(byte[] block) {
            for (int position = 256; position < 4096; position += 256) {
                System.arraycopy(block, 0, block, position, 256);
                block[position] = (byte) (position / 256);
            }
        }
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

        // Revisit the entire allocation at a fixed pace, including the last
        // partial chunk. Never count the local CRC work as a read from the buffer.
        private void runPaced(String run, int mb, long deadline, byte[] block) throws IOException {
            CRC32 crc = new CRC32();
            int blocksPerChunk = (16 << 20) / block.length;
            int totalBlocks = (mb << 20) / block.length;
            ReaderPulse pulse = new ReaderPulse();
            long blocks = 0;
            int slice = 0;
            while (active && SystemClock.elapsedRealtime() < deadline) {
                // Four shorter slices keep the 8 MiB / 100 ms ceiling and 35 ms compute budget.
                // Slow page faults never trigger catch-up reads.
                int busy = (++slice % 4 == 0) ? 8 : 9;
                long until = SystemClock.elapsedRealtime() + busy;
                for (int i = 0; active && i < 32; ++i) {
                    int pos = PacedBlock.position(blocks, totalBlocks);
                    MemoryFile pages = chunks.get(pos / blocksPerChunk);
                    int offset = (pos % blocksPerChunk) * block.length;
                    if (pages.readBytes(block, offset, 0, block.length) != block.length)
                        throw new IOException("Incomplete read");
                    crc.update(block);
                    ++blocks;
                    if (SystemClock.elapsedRealtime() >= until) break;
                }
                while (active && SystemClock.elapsedRealtime() < until) crc.update(block);
                check = crc.getValue();
                long now = SystemClock.elapsedRealtime();
                long cpu = android.os.Process.getElapsedCpuTime();
                if (active && pulse.publish(now, cpu, blocks)) {
                    Log.i("LabLoad", run + " " + android.os.Process.myPid() + " " + mb + " "
                            + now + " " + cpu + " paced-2m25-h4-local " + blocks);
                }
                SystemClock.sleep(25 - busy);
            }
        }

        private void runLoad(Intent intent) {
            String run = intent.getStringExtra("run");
            int mb = intent.getIntExtra("mb", 0);
            boolean paced = intent.getBooleanExtra("paced", false);
            long deadline = SystemClock.elapsedRealtime() + (paced ? 3600000 : 600000);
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
                        if (paced) PacedBlock.fillHeader(block);
                        pages.writeBytes(block, 0, i * block.length, block.length);
                    }
                }
                if (paced) {
                    runPaced(run, mb, deadline, block);
                    return;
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
                Log.e("LabLoad", "Allocation or paced read failed");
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
