package org.androbolic.turn;

import android.app.Activity;
import android.content.Intent;
import android.os.Build;
import android.os.MemoryFile;
import android.os.SystemClock;
import android.util.Log;
import java.io.DataInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.util.ArrayList;
import java.util.Random;
import java.util.zip.CRC32;

/** Bounded foreground working set on a disposable Android 14 emulator. */
public final class Turn extends Activity {
    private static final String DOCUMENT = "turn.bin";
    private static final int INPUT_BYTES = 128 << 20;
    private static final int INPUT_PARTS = 128;
    private static final int INPUT_PAUSE_MS = 25;
    private static final long INPUT_CRC32 = 1116822187L;
    private volatile long generation;

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
    }

    @Override protected void onResume() {
        super.onResume();
        int mb = getIntent().getIntExtra("mb", -1);
        String run = getIntent().getStringExtra("run");
        if (!(Build.HARDWARE.startsWith("ranchu") || Build.HARDWARE.startsWith("goldfish"))
                || Build.VERSION.SDK_INT != 34 || run == null || !run.matches("[a-f0-9]{32}")
                || mb < 1 || mb > 512) {
            finish();
            return;
        }
        long token = ++generation;
        new Thread(() -> open(run, mb, token)).start();
    }

    @Override protected void onPause() {
        ++generation;
        super.onPause();
    }

    // Generate the private input once, during the unloaded primer.
    private boolean prepareDocument(byte[] block, long token, long end) throws IOException {
        if (!getFileStreamPath(DOCUMENT).exists()) {
            for (int i = 0; i < block.length; ++i) block[i] = (byte) (i ^ (i >>> 8));
            try (FileOutputStream out = openFileOutput(DOCUMENT, MODE_PRIVATE)) {
                for (int i = 0; i < INPUT_BYTES / block.length; ++i) {
                    if (generation != token || SystemClock.elapsedRealtime() >= end) return false;
                    block[0] = (byte) i;
                    block[1] = (byte) (i >>> 8);
                    out.write(block);
                }
            }
        }
        return true;
    }

    private boolean fill(String run, int mb, long token, long end, ArrayList<MemoryFile> chunks)
            throws IOException {
        byte[] input = new byte[65536];
        if (!prepareDocument(input, token, end)) return false;
        byte[] block = new byte[65536];
        new Random(7345).nextBytes(block);
        for (int left = mb; left > 0; left -= 8) {
            if (generation != token || SystemClock.elapsedRealtime() >= end) return false;
            int size = Math.min(8, left);
            MemoryFile pages = new MemoryFile("foreground", size << 20);
            chunks.add(pages);
            // Keep the original delay per allocation, including a shorter last chunk.
            for (int part = 0; part < 4; ++part) {
                int limit = Math.min(size * 16, (part + 1) * 32);
                for (int i = part * 32; i < limit; ++i) {
                    block[0]++;
                    pages.writeBytes(block, 0, i * block.length, block.length);
                }
                SystemClock.sleep(mb - left < 128 ? 5 : 20);
            }
        }
        // Hold the entire allocation for the same bounded input in every phase.
        return readDocument(run, mb, token, end, input);
    }

    private boolean readDocument(String run, int mb, long token, long end, byte[] input) throws IOException {
        CRC32 crc = new CRC32();
        int parts = 0, bytes = 0;
        long firstRead = 0, lastRead = 0;
        try (DataInputStream in = new DataInputStream(openFileInput(DOCUMENT))) {
            for (; parts < INPUT_PARTS; ++parts) {
                // A slow read never triggers catch-up work on the next part.
                if (parts > 0) SystemClock.sleep(INPUT_PAUSE_MS);
                for (int i = 0; i < INPUT_BYTES / INPUT_PARTS / input.length; ++i) {
                    if (generation != token || SystemClock.elapsedRealtime() >= end) return false;
                    if (bytes == 0) firstRead = SystemClock.elapsedRealtime();
                    in.readFully(input);
                    if (bytes + input.length == INPUT_BYTES) lastRead = SystemClock.elapsedRealtime();
                    crc.update(input);
                    bytes += input.length;
                }
            }
            if (in.read() != -1) throw new IOException("Unexpected input length");
        }
        if (bytes != INPUT_BYTES || parts != INPUT_PARTS || crc.getValue() != INPUT_CRC32)
            throw new IOException("Invalid input");
        if (generation != token || SystemClock.elapsedRealtime() >= end) return false;
        Log.i("LabTurn", run + " input " + bytes + " " + crc.getValue()
                + " parts " + parts + " pause " + INPUT_PAUSE_MS);
        Log.i("LabTurn", run + " ready " + mb + " " + SystemClock.elapsedRealtime()
                + " from " + firstRead + " until " + lastRead);
        return true;
    }

    private void open(String run, int mb, long token) {
        long end = SystemClock.elapsedRealtime() + 90000;
        ArrayList<MemoryFile> chunks = new ArrayList<>();
        try {
            if (!fill(run, mb, token, end, chunks) || generation != token) return;
            while (generation == token && SystemClock.elapsedRealtime() < end) SystemClock.sleep(25);
            if (generation == token) Log.e("LabTurn", run + " expired");
        } catch (IOException e) {
            Log.e("LabTurn", run + " failed");
        } finally {
            for (MemoryFile pages : chunks) pages.close();
            Log.i("LabTurn", run + " released");
        }
    }
}
