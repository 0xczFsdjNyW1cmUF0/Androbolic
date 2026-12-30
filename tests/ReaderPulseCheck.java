package org.androbolic.acceptance;

import java.io.IOException;

/** Run the real pulse state machine on the host JDK, without Android services or a device. */
public final class ReaderPulseCheck {
    private static void expect(boolean expected, boolean actual) {
        if (expected != actual) throw new AssertionError("Unexpected reader signal");
    }

    private static void regression(long elapsed, long cpu, long blocks) throws IOException {
        Pressure.ReaderPulse pulse = new Pressure.ReaderPulse();
        expect(true, pulse.publish(1000, 100, 50));
        try {
            pulse.publish(elapsed, cpu, blocks);
        } catch (IOException expected) {
            return;
        }
        throw new AssertionError("A decreasing counter must interrupt the reader");
    }

    private static void blockLayout() {
        byte[] block = new byte[65536];
        new java.util.Random(861).nextBytes(block);
        byte[] original = block.clone();
        Pressure.PacedBlock.fillHeader(block);
        // The first 4 KiB model small records with a common structure.
        // The other 60 KiB must keep every original byte.
        for (int i = 0; i < block.length; ++i) {
            byte expected = original[i];
            if (i >= 256 && i < 4096) {
                expected = i % 256 == 0 ? (byte) (i / 256) : original[i % 256];
            }
            if (block[i] != expected) throw new AssertionError("Unexpected background record layout");
        }
    }

    private static void visitEveryBlock(int mib, int first) {
        int count = mib * 16;
        int[] seen = new int[count];
        for (long cursor = first; cursor < first + 4L * count; ++cursor) {
            int pos = Pressure.PacedBlock.position(cursor, count);
            if (pos < 0 || pos >= count || (cursor % 4 != 0 && pos >= count / 4))
                throw new AssertionError("Invalid working set position");
            ++seen[pos];
        }
        // One visit per block in the full sweep and 12 extra visits per hot block.
        for (int i = 0; i < count; ++i) {
            if (seen[i] != (i < count / 4 ? 13 : 1))
                throw new AssertionError("Incomplete or unbalanced memory sweep");
        }
    }

    public static void main(String[] args) throws IOException {
        blockLayout();
        for (int mib : new int[]{1, 16, 17, 320, 448, 768}) {
            for (int first : new int[]{0, 1, 2, 3, 3841, 1234567}) visitEveryBlock(mib, first);
        }
        Pressure.ReaderPulse pulse = new Pressure.ReaderPulse();
        expect(true, pulse.publish(1000, 100, 50));
        expect(false, pulse.publish(1299, 110, 60));
        expect(true, pulse.publish(1300, 110, 61));
        // A completed block may still be in the same integer millisecond of CPU time.
        expect(false, pulse.publish(1600, 110, 62));
        expect(false, pulse.publish(1800, 110, 63));
        expect(true, pulse.publish(1825, 111, 64));
        expect(false, pulse.publish(2125, 120, 64));
        expect(true, pulse.publish(2150, 121, 65));
        regression(999, 110, 51);
        regression(1300, 99, 51);
        regression(1300, 110, 49);
    }
}
