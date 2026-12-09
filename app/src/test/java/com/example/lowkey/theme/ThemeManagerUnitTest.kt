package com.example.lowkey.theme

import androidx.appcompat.app.AppCompatDelegate
import org.junit.Assert.assertEquals
import org.junit.Test

class ThemeManagerUnitTest {

    @Test
    fun unsetOrUnknownPreferenceDefaultsToLightMode() {
        assertEquals(ThemeManager.MODE_LIGHT, ThemeManager.resolveThemeMode(null))
        assertEquals(ThemeManager.MODE_LIGHT, ThemeManager.resolveThemeMode(""))
        assertEquals(ThemeManager.MODE_LIGHT, ThemeManager.resolveThemeMode("system"))
        assertEquals(ThemeManager.MODE_LIGHT, ThemeManager.resolveThemeMode("auto"))
    }

    @Test
    fun darkPreferenceResolvesToDarkMode() {
        assertEquals(ThemeManager.MODE_DARK, ThemeManager.resolveThemeMode(ThemeManager.MODE_DARK))
        assertEquals(ThemeManager.MODE_LIGHT, ThemeManager.resolveThemeMode(ThemeManager.MODE_LIGHT))
    }

    @Test
    fun nightModeMappingNeverFallsBackToSystemTheme() {
        assertEquals(
            AppCompatDelegate.MODE_NIGHT_NO,
            ThemeManager.nightModeForTheme(ThemeManager.MODE_LIGHT)
        )
        assertEquals(
            AppCompatDelegate.MODE_NIGHT_YES,
            ThemeManager.nightModeForTheme(ThemeManager.MODE_DARK)
        )
        assertEquals(
            AppCompatDelegate.MODE_NIGHT_NO,
            ThemeManager.nightModeForTheme("unexpected")
        )
    }
}
