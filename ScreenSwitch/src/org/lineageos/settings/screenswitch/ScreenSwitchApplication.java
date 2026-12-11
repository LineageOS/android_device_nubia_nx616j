/*
 * SPDX-FileCopyrightText: 2026 The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package org.lineageos.settings.screenswitch;

import android.app.Application;

public class ScreenSwitchApplication extends Application {
    @Override
    public void onCreate() {
        super.onCreate();
        ScreenSwitchController.get(this).start();
    }
}
