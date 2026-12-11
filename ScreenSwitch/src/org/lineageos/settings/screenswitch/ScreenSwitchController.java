/*
 * SPDX-FileCopyrightText: 2026 The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package org.lineageos.settings.screenswitch;

import android.app.ActivityTaskManager;
import android.app.AlertDialog;
import android.app.KeyguardManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraManager;
import android.hardware.display.DisplayManager;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.telecom.TelecomManager;
import android.util.Log;
import android.view.ContextThemeWrapper;
import android.view.Display;
import android.view.WindowManager;
import android.widget.Toast;

import java.util.HashSet;
import java.util.Set;

/**
 * Switches between the front and the back screen. Both are modes of the same display: the kernel
 * drives the back panel whenever the 720x1520 mode is active, so a switch is a change of the
 * user preferred display mode. The display device config maps each mode to its own density.
 */
public final class ScreenSwitchController {
    private static final String TAG = "ScreenSwitch";

    public static final int SCREEN_FRONT = 0;
    public static final int SCREEN_BACK = 1;

    public static final String ACTION_DUAL_PRESS =
            "org.lineageos.settings.screenswitch.DUAL_PRESS";
    public static final String EXTRA_PRESSED = "pressed";

    // Gravity on the Z axis past which the screen counts as turned over, as on stock
    private static final float FLIP_THRESHOLD = 1.71f;
    // Camera apps close and reopen cameras when they switch between them
    private static final long CAMERA_CLOSE_DELAY_MS = 2000;

    private static ScreenSwitchController sInstance;

    private final Context mContext;
    private final Handler mHandler = new Handler(Looper.getMainLooper());
    private final DisplayManager mDisplayManager;
    private final CameraManager mCameraManager;
    private final SensorManager mSensorManager;
    private final Sensor mGravitySensor;

    private final Set<String> mCamerasInUse = new HashSet<>();
    private final Set<String> mFrontCameras = new HashSet<>();
    private boolean mSwitchedForCamera;
    private boolean mFlipListening;
    private AlertDialog mCameraDialog;

    public static synchronized ScreenSwitchController get(Context context) {
        if (sInstance == null) {
            sInstance = new ScreenSwitchController(context.getApplicationContext());
        }
        return sInstance;
    }

    private ScreenSwitchController(Context context) {
        mContext = context;
        mDisplayManager = context.getSystemService(DisplayManager.class);
        mCameraManager = context.getSystemService(CameraManager.class);
        mSensorManager = context.getSystemService(SensorManager.class);
        mGravitySensor = mSensorManager.getDefaultSensor(Sensor.TYPE_GRAVITY);
    }

    public void start() {
        // Like stock, always start on the front screen
        if (getCurrentScreen() != SCREEN_FRONT) {
            applyScreen(SCREEN_FRONT);
        }

        try {
            for (String id : mCameraManager.getCameraIdList()) {
                Integer facing = mCameraManager.getCameraCharacteristics(id)
                        .get(CameraCharacteristics.LENS_FACING);
                if (facing != null && facing == CameraCharacteristics.LENS_FACING_FRONT) {
                    mFrontCameras.add(id);
                }
            }
        } catch (CameraAccessException e) {
            Log.e(TAG, "Failed to list cameras", e);
        }
        mCameraManager.registerAvailabilityCallback(mCameraCallback, mHandler);

        // Sent by the key handler in system_server, which runs as the same uid
        mContext.registerReceiver(new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                setDualFingerprintPressed(intent.getBooleanExtra(EXTRA_PRESSED, false));
            }
        }, new IntentFilter(ACTION_DUAL_PRESS), Context.RECEIVER_NOT_EXPORTED);

        // The preferred mode is persistent, so the next boot starts on the front screen
        mContext.registerReceiver(new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                if (getCurrentScreen() != SCREEN_FRONT) {
                    applyScreen(SCREEN_FRONT);
                }
            }
        }, new IntentFilter(Intent.ACTION_SHUTDOWN), Context.RECEIVER_EXPORTED);
    }

    public int getCurrentScreen() {
        Display.Mode mode = mDisplayManager.getDisplay(Display.DEFAULT_DISPLAY).getMode();
        return mode.getPhysicalWidth() < findMode(SCREEN_FRONT).getPhysicalWidth()
                ? SCREEN_BACK : SCREEN_FRONT;
    }

    /** The largest mode belongs to the front screen, the smallest one to the back screen. */
    private Display.Mode findMode(int screen) {
        Display.Mode found = null;
        for (Display.Mode mode :
                mDisplayManager.getDisplay(Display.DEFAULT_DISPLAY).getSupportedModes()) {
            if (found == null
                    || (screen == SCREEN_FRONT) == (mode.getPhysicalWidth() > found.getPhysicalWidth())) {
                found = mode;
            }
        }
        return found;
    }

    /**
     * Switches to the given screen unless something forbids it, telling the user why not.
     *
     * @param forCamera the switch comes from the camera notification, so an open camera is fine
     */
    public boolean requestSwitch(int screen, boolean forCamera) {
        if (screen == getCurrentScreen()) {
            return true;
        }

        int reason = getBlockReason(forCamera);
        if (reason != 0) {
            Log.i(TAG, "Not switching: " + mContext.getResources().getResourceEntryName(reason));
            Toast.makeText(mContext, reason, Toast.LENGTH_SHORT).show();
            return false;
        }

        applyScreen(screen);
        return true;
    }

    private int getBlockReason(boolean forCamera) {
        TelecomManager telecom = mContext.getSystemService(TelecomManager.class);
        if (telecom != null && telecom.isInCall()) {
            return R.string.blocked_call;
        }
        if (mContext.getSystemService(KeyguardManager.class).isKeyguardLocked()) {
            return R.string.blocked_keyguard;
        }
        if (!forCamera && !mCamerasInUse.isEmpty()) {
            return R.string.blocked_camera;
        }
        if (isGameInForeground()) {
            return R.string.blocked_game;
        }
        return 0;
    }

    private boolean isGameInForeground() {
        try {
            ActivityTaskManager.RootTaskInfo task =
                    ActivityTaskManager.getService().getFocusedRootTaskInfo();
            if (task == null || task.topActivity == null) {
                return false;
            }
            ApplicationInfo info = mContext.getPackageManager().getApplicationInfo(
                    task.topActivity.getPackageName(), 0);
            return info.category == ApplicationInfo.CATEGORY_GAME
                    || (info.flags & ApplicationInfo.FLAG_IS_GAME) != 0;
        } catch (Exception e) {
            return false;
        }
    }

    private void applyScreen(int screen) {
        Display.Mode mode = findMode(screen);
        Log.i(TAG, "Switching to the " + (screen == SCREEN_BACK ? "back" : "front") + " screen, "
                + mode.getPhysicalWidth() + "x" + mode.getPhysicalHeight());
        mDisplayManager.setGlobalUserPreferredDisplayMode(new Display.Mode(
                mode.getPhysicalWidth(), mode.getPhysicalHeight(), mode.getRefreshRate()));
    }

    // Both fingerprint sensors held: turn the phone over to switch

    private void setDualFingerprintPressed(boolean pressed) {
        if (pressed && !mFlipListening && mGravitySensor != null
                && mContext.getSystemService(PowerManager.class).isInteractive()) {
            mFlipListening = true;
            mSensorManager.registerListener(mGravityListener, mGravitySensor,
                    SensorManager.SENSOR_DELAY_GAME, mHandler);
            Vibrator vibrator = mContext.getSystemService(Vibrator.class);
            if (vibrator != null && vibrator.hasVibrator()) {
                vibrator.vibrate(VibrationEffect.createPredefined(VibrationEffect.EFFECT_TICK));
            }
        } else if (!pressed) {
            stopFlipListening();
        }
    }

    private void stopFlipListening() {
        if (mFlipListening) {
            mFlipListening = false;
            mSensorManager.unregisterListener(mGravityListener);
        }
    }

    private final SensorEventListener mGravityListener = new SensorEventListener() {
        @Override
        public void onSensorChanged(SensorEvent event) {
            float z = event.values[2];
            int screen = getCurrentScreen();
            if (screen == SCREEN_FRONT && z < -FLIP_THRESHOLD) {
                stopFlipListening();
                requestSwitch(SCREEN_BACK, false);
            } else if (screen == SCREEN_BACK && z > FLIP_THRESHOLD) {
                stopFlipListening();
                requestSwitch(SCREEN_FRONT, false);
            }
        }

        @Override
        public void onAccuracyChanged(Sensor sensor, int accuracy) {
        }
    };

    // There is no front camera, the front facing one is the main sensor for selfies on the
    // back screen, so offer the screen that faces the user of the opened camera. Opening one
    // camera also makes the conflicting ones unavailable, so track opens and closes.
    private final CameraManager.AvailabilityCallback mCameraCallback =
            new CameraManager.AvailabilityCallback() {
        @Override
        public void onCameraOpened(String id, String packageId) {
            mCamerasInUse.add(id);
            mHandler.removeCallbacks(mCameraClosed);
            int target = mFrontCameras.contains(id) ? SCREEN_BACK : SCREEN_FRONT;
            if (target == getCurrentScreen() || getBlockReason(true) != 0) {
                return;
            }
            showCameraDialog(target);
        }

        @Override
        public void onCameraClosed(String id) {
            mCamerasInUse.remove(id);
            if (mCamerasInUse.isEmpty()) {
                mHandler.postDelayed(mCameraClosed, CAMERA_CLOSE_DELAY_MS);
            }
        }
    };

    private final Runnable mCameraClosed = this::onCameraClosed;

    private void onCameraClosed() {
        dismissCameraDialog();
        if (mSwitchedForCamera) {
            mSwitchedForCamera = false;
            if (getCurrentScreen() == SCREEN_BACK) {
                applyScreen(SCREEN_FRONT);
            }
        }
    }

    /** A dialog over everything, so the offer can't be missed like a notification. */
    private void showCameraDialog(int target) {
        dismissCameraDialog();
        boolean toBack = target == SCREEN_BACK;
        AlertDialog dialog = new AlertDialog.Builder(new ContextThemeWrapper(mContext,
                        android.R.style.Theme_DeviceDefault_DayNight))
                .setIcon(R.drawable.ic_screen_switch)
                .setTitle(toBack ? R.string.camera_back_title : R.string.camera_front_title)
                .setMessage(toBack ? R.string.camera_back_text : R.string.camera_front_text)
                .setPositiveButton(toBack ? R.string.camera_back_ok : R.string.camera_front_ok,
                        (d, which) -> switchForCamera(target))
                .setNegativeButton(toBack ? android.R.string.cancel : R.string.camera_front_stay,
                        null)
                .create();
        dialog.getWindow().setType(WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY);
        dialog.setOnDismissListener(d -> mCameraDialog = null);
        dialog.show();
        mCameraDialog = dialog;
    }

    private void dismissCameraDialog() {
        if (mCameraDialog != null) {
            mCameraDialog.dismiss();
            mCameraDialog = null;
        }
    }

    private void switchForCamera(int target) {
        if (requestSwitch(target, true)) {
            mSwitchedForCamera = target == SCREEN_BACK;
        }
    }
}
