package com.example.lowkey.theme

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatDelegate
import androidx.appcompat.widget.SwitchCompat
import androidx.core.content.ContextCompat
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.example.lowkey.AppearanceActivity
import com.example.lowkey.ChangePasswordActivity
import com.example.lowkey.DashboardActivity
import com.example.lowkey.EditProfileActivity
import com.example.lowkey.LoginActivity
import com.example.lowkey.MainActivity
import com.example.lowkey.PinActivity
import com.example.lowkey.ProfileActivity
import com.example.lowkey.R
import com.example.lowkey.SignupActivity
import com.example.lowkey.SplashActivity
import com.example.lowkey.accelerometer.MonitoringService
import com.example.lowkey.security.ProtectionOverlayService
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Verifies global Light/Dark theme consistency across all LOWKEY activities:
 * 1. Fresh install defaults to Light Mode across every screen (never follows system dark mode).
 * 2. Enabling Dark Mode switches all screens (including PIN & Biometric) to Dark Mode.
 * 3. Persisted Dark Mode survives simulated app restart / cold start.
 * 4. Switching back to Light Mode updates all screens and persists across restart.
 *
 * Always snapshots and restores existing "LowkeyUser" SharedPreferences so no
 * existing user data or credentials on the device are lost or modified.
 */
@RunWith(AndroidJUnit4::class)
class GlobalThemeConsistencyInstrumentedTest {

    companion object {
        private val LIGHT_BG = Color.parseColor("#F4F7FA")
        private val LIGHT_PRIMARY_TEXT = Color.parseColor("#13202C")
        private val LIGHT_SURFACE_CARD = Color.parseColor("#FFFFFF")

        private val DARK_BG = Color.parseColor("#0E1520")
        private val DARK_PRIMARY_TEXT = Color.parseColor("#F1F5F9")
        private val DARK_SURFACE_CARD = Color.parseColor("#16202E")
    }

    private lateinit var targetContext: Context
    private lateinit var prefs: SharedPreferences
    private lateinit var snapshot: Map<String, *>

    @Before
    fun snapshotPreferences() {
        targetContext = InstrumentationRegistry.getInstrumentation().targetContext
        prefs = targetContext.getSharedPreferences(ThemeManager.PREFS_NAME, Context.MODE_PRIVATE)
        snapshot = HashMap(prefs.all)

        // Ensure monitoring stays OFF during theme UI verification
        prefs.edit().putBoolean("isMonitoring", false).commit()
    }

    @After
    fun restorePreferencesAndTheme() {
        targetContext.stopService(Intent(targetContext, ProtectionOverlayService::class.java))
        targetContext.stopService(Intent(targetContext, MonitoringService::class.java))

        val editor = prefs.edit().clear()
        for ((key, value) in snapshot) {
            when (value) {
                is String -> editor.putString(key, value)
                is Boolean -> editor.putBoolean(key, value)
                is Int -> editor.putInt(key, value)
                is Long -> editor.putLong(key, value)
                is Float -> editor.putFloat(key, value)
                is Set<*> -> {
                    @Suppress("UNCHECKED_CAST")
                    editor.putStringSet(key, value as Set<String>)
                }
            }
        }
        editor.putBoolean("isMonitoring", false)
        editor.commit()

        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            ThemeManager.applySavedTheme(targetContext)
        }
        InstrumentationRegistry.getInstrumentation().waitForIdleSync()
    }

    @Test
    fun appearanceActivityIsRegisteredInManifest() {
        val resolved = targetContext.packageManager.resolveActivity(
            Intent(targetContext, AppearanceActivity::class.java),
            0
        )
        assertNotNull("AppearanceActivity must be registered in AndroidManifest.xml", resolved)
    }

    @Test
    fun test1_freshInstallationDefaultsToLightModeAcrossAllScreens() {
        prefs.edit().remove(ThemeManager.KEY_THEME_MODE).commit()
        assertEquals(ThemeManager.MODE_LIGHT, ThemeManager.getSavedThemeMode(targetContext))
        assertFalse(ThemeManager.isDarkModeEnabled(targetContext))

        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            ThemeManager.applySavedTheme(targetContext)
        }
        assertEquals(AppCompatDelegate.MODE_NIGHT_NO, AppCompatDelegate.getDefaultNightMode())

        assertAllScreensUseTheme(expectDark = false)

        ActivityScenario.launch(ProfileActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val status = activity.findViewById<TextView>(R.id.tvAppearanceStatus).text.toString()
                assertTrue("Expected Light Mode label in Profile, got: $status", status.contains("Light Mode"))
            }
        }
    }

    @Test
    fun test2_darkModeToggleAppliesGloballyToAllScreens() {
        prefs.edit().remove(ThemeManager.KEY_THEME_MODE).commit()
        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            ThemeManager.applySavedTheme(targetContext)
        }

        ActivityScenario.launch(AppearanceActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val toggle = activity.findViewById<SwitchCompat>(R.id.switchDarkMode)
                assertFalse("Fresh install switch should start unchecked", toggle.isChecked)
                toggle.performClick()
            }
            InstrumentationRegistry.getInstrumentation().waitForIdleSync()
        }

        assertTrue(ThemeManager.isDarkModeEnabled(targetContext))
        assertEquals(ThemeManager.MODE_DARK, ThemeManager.getSavedThemeMode(targetContext))
        assertEquals(AppCompatDelegate.MODE_NIGHT_YES, AppCompatDelegate.getDefaultNightMode())

        assertAllScreensUseTheme(expectDark = true)

        ActivityScenario.launch(ProfileActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val status = activity.findViewById<TextView>(R.id.tvAppearanceStatus).text.toString()
                assertTrue("Expected Dark Mode label in Profile, got: $status", status.contains("Dark Mode"))
            }
        }
    }

    @Test
    fun test3_darkModePersistsAcrossSimulatedAppRestart() {
        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            ThemeManager.setDarkModeEnabled(targetContext, true)
        }
        InstrumentationRegistry.getInstrumentation().waitForIdleSync()

        // Simulate a fresh process launch where AppCompatDelegate hasn't been configured yet
        // and LowkeyApplication.onCreate() reads SharedPreferences and applies the saved theme.
        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM)
            ThemeManager.applySavedTheme(targetContext)
        }

        assertEquals(ThemeManager.MODE_DARK, ThemeManager.getSavedThemeMode(targetContext))
        assertEquals(AppCompatDelegate.MODE_NIGHT_YES, AppCompatDelegate.getDefaultNightMode())

        assertActivityUsesTheme(SplashActivity::class.java, expectDark = true)
        assertActivityUsesTheme(MainActivity::class.java, expectDark = true)
        assertActivityUsesTheme(SignupActivity::class.java, expectDark = true)
        assertActivityUsesTheme(DashboardActivity::class.java, expectDark = true)
        assertActivityUsesTheme(PinActivity::class.java, expectDark = true)
    }

    @Test
    fun test4_switchingBackToLightModeRestoresLightEverywhereAndPersists() {
        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            ThemeManager.setDarkModeEnabled(targetContext, true)
        }
        InstrumentationRegistry.getInstrumentation().waitForIdleSync()

        ActivityScenario.launch(AppearanceActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val toggle = activity.findViewById<SwitchCompat>(R.id.switchDarkMode)
                assertTrue("Dark mode switch should be checked before switching back", toggle.isChecked)
                activity.findViewById<LinearLayout>(R.id.optionLightMode).performClick()
            }
            InstrumentationRegistry.getInstrumentation().waitForIdleSync()
        }

        assertFalse(ThemeManager.isDarkModeEnabled(targetContext))
        assertEquals(ThemeManager.MODE_LIGHT, ThemeManager.getSavedThemeMode(targetContext))
        assertEquals(AppCompatDelegate.MODE_NIGHT_NO, AppCompatDelegate.getDefaultNightMode())

        // Simulate restart after switching back to Light Mode
        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM)
            ThemeManager.applySavedTheme(targetContext)
        }
        assertEquals(AppCompatDelegate.MODE_NIGHT_NO, AppCompatDelegate.getDefaultNightMode())

        assertAllScreensUseTheme(expectDark = false)
    }

    private fun assertAllScreensUseTheme(expectDark: Boolean) {
        val activities: List<Class<out Activity>> = listOf(
            SplashActivity::class.java,
            MainActivity::class.java,
            LoginActivity::class.java,
            SignupActivity::class.java,
            DashboardActivity::class.java,
            ProfileActivity::class.java,
            EditProfileActivity::class.java,
            AppearanceActivity::class.java,
            PinActivity::class.java,
            ChangePasswordActivity::class.java
        )
        for (activityClass in activities) {
            assertActivityUsesTheme(activityClass, expectDark)
        }
    }

    private fun <T : Activity> assertActivityUsesTheme(
        activityClass: Class<T>,
        expectDark: Boolean
    ) {
        val expectedUiNight = if (expectDark) {
            Configuration.UI_MODE_NIGHT_YES
        } else {
            Configuration.UI_MODE_NIGHT_NO
        }
        val expectedBg = if (expectDark) DARK_BG else LIGHT_BG
        val expectedPrimaryText = if (expectDark) DARK_PRIMARY_TEXT else LIGHT_PRIMARY_TEXT
        val expectedCardBg = if (expectDark) DARK_SURFACE_CARD else LIGHT_SURFACE_CARD

        ActivityScenario.launch(activityClass).use { scenario ->
            scenario.onActivity { activity ->
                val name = activityClass.simpleName
                val actualUiNight =
                    activity.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK
                assertEquals(
                    "$name uiMode night mask mismatch (expectDark=$expectDark)",
                    expectedUiNight,
                    actualUiNight
                )

                assertEquals(
                    "$name screen_background color mismatch",
                    expectedBg,
                    ContextCompat.getColor(activity, R.color.screen_background)
                )
                assertEquals(
                    "$name primary_text color mismatch",
                    expectedPrimaryText,
                    ContextCompat.getColor(activity, R.color.primary_text)
                )
                assertEquals(
                    "$name surface_card color mismatch",
                    expectedCardBg,
                    ContextCompat.getColor(activity, R.color.surface_card)
                )

                val contentView = activity.findViewById<ViewGroup>(android.R.id.content)
                val rootChild = contentView.getChildAt(0)
                val rootBg = (rootChild?.background as? ColorDrawable)?.color
                assertEquals(
                    "$name root layout background mismatch",
                    expectedBg,
                    rootBg
                )

                assertEquals(
                    "$name statusBarColor mismatch",
                    expectedBg,
                    activity.window.statusBarColor
                )
            }
        }
    }
}
