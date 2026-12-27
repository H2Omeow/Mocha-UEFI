package org.mocha.kexec;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Typeface;
import android.os.Bundle;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;

/**
 * One screen: "检查" runs the root helper with --check (no side effects);
 * "启动 Windows 固件" is enabled only after a passing check and asks once more
 * before running --go. The helper is the only code that touches the system.
 */
public final class MainActivity extends Activity {
    private TextView log;
    private ScrollView scroll;
    private Button checkButton;
    private Button goButton;
    private boolean checked;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        int pad = (int) (16 * getResources().getDisplayMetrics().density);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(pad, pad, pad, pad);

        TextView title = new TextView(this);
        title.setText("Mocha：从安卓临时启动 Windows 固件");
        title.setTextSize(20);
        root.addView(title);

        TextView note = new TextView(this);
        note.setText("只在内存中启动，不写任何分区。\n"
                + "镜像：内部存储/Download/Mocha-kexec/" + Pins.IMAGE_NAME + "\n"
                + "启动后安卓立即结束，未保存的内容会丢失。\n"
                + "长按电源键关机，再正常开机，就回到安卓。");
        note.setPadding(0, pad / 2, 0, pad / 2);
        root.addView(note);

        checkButton = new Button(this);
        checkButton.setText("检查");
        checkButton.setOnClickListener(v -> run("--check"));
        root.addView(checkButton);

        goButton = new Button(this);
        goButton.setText("启动 Windows 固件");
        goButton.setEnabled(false);
        goButton.setOnClickListener(v -> confirmGo());
        root.addView(goButton);

        scroll = new ScrollView(this);
        log = new TextView(this);
        log.setTypeface(Typeface.MONOSPACE);
        log.setTextIsSelectable(true);
        scroll.addView(log);
        root.addView(scroll, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));

        setContentView(root);
    }

    private void confirmGo() {
        new AlertDialog.Builder(this)
                .setTitle("确认启动")
                .setMessage("安卓会立即结束，效果接近直接断电，未保存的内容会丢失。\n"
                        + "固件只在内存中运行，不写任何分区。\n"
                        + "要回到安卓：长按电源键关机，再正常开机。")
                .setPositiveButton("启动", (d, w) -> run("--go"))
                .setNegativeButton("取消", null)
                .show();
    }

    private File helper() {
        return new File(getApplicationInfo().nativeLibraryDir, "libmochakexec.so");
    }

    private void append(String line) {
        runOnUiThread(() -> {
            log.append(line + "\n");
            scroll.post(() -> scroll.fullScroll(ScrollView.FOCUS_DOWN));
        });
    }

    private void run(String mode) {
        checkButton.setEnabled(false);
        goButton.setEnabled(false);
        append("$ mocha-kexec " + mode);
        new Thread(() -> {
            int rc = -1;
            try {
                File h = helper();
                String hex = sha256(h);
                if (!Pins.HELPER_SHA256.equals(hex)) {
                    append("FAIL: 小程序哈希不符 " + hex);
                } else {
                    Process p = new ProcessBuilder("su", "-c", "'" + h.getAbsolutePath() + "' " + mode)
                            .redirectErrorStream(true).start();
                    p.getOutputStream().close();
                    try (BufferedReader r = new BufferedReader(
                            new InputStreamReader(p.getInputStream(), StandardCharsets.UTF_8))) {
                        String line;
                        while ((line = r.readLine()) != null) {
                            append(line);
                        }
                    }
                    rc = p.waitFor();
                }
            } catch (IOException e) {
                append("FAIL: 无法运行 su（" + e.getMessage() + "）");
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                append("FAIL: 被中断");
            }
            final int code = rc;
            runOnUiThread(() -> finished(mode, code));
        }).start();
    }

    private void finished(String mode, int rc) {
        append("退出码 " + rc);
        checked = "--check".equals(mode) && rc == 0;
        checkButton.setEnabled(true);
        goButton.setEnabled(checked);
    }

    private static String sha256(File f) throws IOException {
        MessageDigest md;
        try {
            md = MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException e) {
            throw new IOException(e);
        }
        byte[] buf = new byte[65536];
        try (InputStream in = new FileInputStream(f)) {
            int n;
            while ((n = in.read(buf)) > 0) {
                md.update(buf, 0, n);
            }
        }
        StringBuilder sb = new StringBuilder();
        for (byte b : md.digest()) {
            sb.append(String.format("%02x", b & 0xff));
        }
        return sb.toString();
    }
}
