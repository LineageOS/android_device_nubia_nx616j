/*
 * SPDX-FileCopyrightText: 2026 The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package org.lineageos.settings.screenswitch;

import android.service.quicksettings.Tile;
import android.service.quicksettings.TileService;

public class ScreenSwitchTileService extends TileService {
    @Override
    public void onStartListening() {
        updateTile();
    }

    @Override
    public void onClick() {
        ScreenSwitchController controller = ScreenSwitchController.get(this);
        int target = controller.getCurrentScreen() == ScreenSwitchController.SCREEN_BACK
                ? ScreenSwitchController.SCREEN_FRONT : ScreenSwitchController.SCREEN_BACK;
        controller.requestSwitch(target, false);
        updateTile();
    }

    private void updateTile() {
        Tile tile = getQsTile();
        if (tile == null) {
            return;
        }
        boolean back = ScreenSwitchController.get(this).getCurrentScreen()
                == ScreenSwitchController.SCREEN_BACK;
        tile.setState(back ? Tile.STATE_ACTIVE : Tile.STATE_INACTIVE);
        tile.setSubtitle(getString(back ? R.string.tile_back : R.string.tile_front));
        tile.updateTile();
    }
}
