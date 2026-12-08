package com.example.lowkey

import android.content.Context
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.content.edit

object ThemeManager {

    private const val PREFS_NAME = "LowkeyUser"
    private const val KEY_IS_DARK_MODE = "is_dark_mode"

    fun isDarkMode(context: Context): Boolean {
        val preferences = context.getSharedPreferences(
            PREFS_NAME,
            Context.MODE_PRIVATE
        )
        return preferences.getBoolean(KEY_IS_DARK_MODE, true)
    }

    fun setDarkMode(context: Context, isDark: Boolean) {
        context.getSharedPreferences(
            PREFS_NAME,
            Context.MODE_PRIVATE
        ).edit {
            putBoolean(KEY_IS_DARK_MODE, isDark)
        }

        applyNightMode(isDark)
    }

    fun applySavedTheme(context: Context) {
        applyNightMode(isDarkMode(context))
    }

    private fun applyNightMode(isDark: Boolean) {
        val targetMode = if (isDark) {
            AppCompatDelegate.MODE_NIGHT_YES
        } else {
            AppCompatDelegate.MODE_NIGHT_NO
        }

        if (AppCompatDelegate.getDefaultNightMode() != targetMode) {
            AppCompatDelegate.setDefaultNightMode(targetMode)
        }
    }
}
