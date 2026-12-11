/*
 * SPDX-FileCopyrightText: 2026 The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package org.lineageos.settings.screenswitch;

import android.content.Context;
import android.content.Intent;
import android.os.UserHandle;
import android.view.KeyEvent;

import com.android.internal.os.DeviceKeyHandler;

/**
 * Runs in system_server. The side fingerprint sensors report a touch as KEY_F3 (left) and KEY_F4
 * (right); holding both at once arms the flip gesture of the screen switch app.
 */
public class KeyHandler implements DeviceKeyHandler {
    // Both sensors have to be touched within this time of each other, as on stock
    private static final long DUAL_PRESS_WINDOW_MS = 1000;

    private static final String PACKAGE_NAME = "org.lineageos.settings.screenswitch";

    private final Context mContext;

    private long mLeftDownTime = -1;
    private long mRightDownTime = -1;
    private boolean mDualPressed;

    public KeyHandler(Context context) {
        mContext = context;
    }

    @Override
    public KeyEvent handleKeyEvent(KeyEvent event) {
        int keyCode = event.getKeyCode();
        if (keyCode != KeyEvent.KEYCODE_F3 && keyCode != KeyEvent.KEYCODE_F4) {
            return event;
        }

        boolean down = event.getAction() == KeyEvent.ACTION_DOWN;
        if (down && event.getRepeatCount() > 0) {
            return null;
        }

        long time = down ? event.getDownTime() : -1;
        if (keyCode == KeyEvent.KEYCODE_F3) {
            mLeftDownTime = time;
        } else {
            mRightDownTime = time;
        }

        if (down && !mDualPressed && mLeftDownTime >= 0 && mRightDownTime >= 0
                && Math.abs(mLeftDownTime - mRightDownTime) < DUAL_PRESS_WINDOW_MS) {
            setDualPressed(true);
        } else if (!down && mDualPressed) {
            setDualPressed(false);
        }

        // The keys only mirror fingerprint touches, apps have no use for them
        return null;
    }

    private void setDualPressed(boolean pressed) {
        mDualPressed = pressed;
        mContext.sendBroadcastAsUser(new Intent(ScreenSwitchController.ACTION_DUAL_PRESS)
                .setPackage(PACKAGE_NAME)
                .putExtra(ScreenSwitchController.EXTRA_PRESSED, pressed)
                .addFlags(Intent.FLAG_RECEIVER_FOREGROUND), UserHandle.SYSTEM);
    }
}
