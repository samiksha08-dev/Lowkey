package com.example.lowkey.theme

import android.content.Context
import androidx.appcompat.app.AppCompatDelegate

/**
 * Single centralized theme manager for the entire LOWKEY application.
 *
 * - Default on fresh installation (when no preference is saved): Light Mode.
 * - Never delegates to the Android system dark-mode setting.
 * - Persists the user's explicit selection ("light" or "dark") in SharedPreferences.
 */
object ThemeManager {

    const val PREFS_NAME = "LowkeyUser"
    const val KEY_THEME_MODE = "app_theme_mode"

    const val MODE_LIGHT = "light"
    const val MODE_DARK = "dark"

    fun resolveThemeMode(savedValue: String?): String {
        return if (savedValue == MODE_DARK) MODE_DARK else MODE_LIGHT
    }

    fun nightModeForTheme(themeMode: String): Int {
        return if (resolveThemeMode(themeMode) == MODE_DARK) {
            AppCompatDelegate.MODE_NIGHT_YES
        } else {
            AppCompatDelegate.MODE_NIGHT_NO
        }
    }

    fun getSavedThemeMode(context: Context): String {
        val prefs = context.applicationContext.getSharedPreferences(
            PREFS_NAME,
            Context.MODE_PRIVATE
        )
        return resolveThemeMode(prefs.getString(KEY_THEME_MODE, null))
    }

    fun isDarkModeEnabled(context: Context): Boolean {
        return getSavedThemeMode(context) == MODE_DARK
    }

    fun applySavedTheme(context: Context) {
        applyNightMode(isDarkModeEnabled(context))
    }

    fun setDarkModeEnabled(context: Context, darkMode: Boolean) {
        val modeValue = if (darkMode) MODE_DARK else MODE_LIGHT
        context.applicationContext
            .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putString(KEY_THEME_MODE, modeValue)
            .commit()

        applyNightMode(darkMode)
    }

    private fun applyNightMode(darkMode: Boolean) {
        val targetMode = nightModeForTheme(if (darkMode) MODE_DARK else MODE_LIGHT)
        if (AppCompatDelegate.getDefaultNightMode() != targetMode) {
            AppCompatDelegate.setDefaultNightMode(targetMode)
        }
    }
}
