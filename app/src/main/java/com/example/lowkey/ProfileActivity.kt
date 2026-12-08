package com.example.lowkey

import android.content.Intent
import android.os.Bundle
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat

class ProfileActivity : AppCompatActivity() {

    private lateinit var profileName: TextView
    private lateinit var profileEmail: TextView
    private lateinit var detailName: TextView
    private lateinit var detailEmail: TextView
    private lateinit var accessibilitySummary: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContentView(R.layout.activity_profile)

        ViewCompat.setOnApplyWindowInsetsListener(
            findViewById(R.id.profileRoot)
        ) { view, insets ->
            val systemBars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars()
            )
            view.setPadding(
                systemBars.left,
                systemBars.top,
                systemBars.right,
                systemBars.bottom
            )
            insets
        }

        profileName =
            findViewById(R.id.tvProfileName)

        profileEmail =
            findViewById(R.id.tvProfileEmail)

        detailName =
            findViewById(R.id.tvDetailName)

        detailEmail =
            findViewById(R.id.tvDetailEmail)

        accessibilitySummary =
            findViewById(R.id.tvAccessibilityThemeSummary)

        val homeTab =
            findViewById<TextView>(R.id.profileNavHome)

        val pinRow =
            findViewById<LinearLayout>(R.id.rowPin)

        val biometricRow =
            findViewById<LinearLayout>(R.id.rowBiometric)

        val accessibilityRow =
            findViewById<LinearLayout>(R.id.rowAccessibility)

        val editProfileIcon =
            findViewById<TextView>(R.id.tvEditProfile)

        val editProfile =
            findViewById<Button>(R.id.btnEditProfile)

        val changePassword =
            findViewById<Button>(R.id.btnChangePassword)

        val logout =
            findViewById<Button>(R.id.btnLogout)

        refreshProfileUi()

        // HOME
        homeTab.setOnClickListener {

            startActivity(
                Intent(this, DashboardActivity::class.java)
            )

            finish()
        }

        // EDIT PROFILE
        editProfileIcon.setOnClickListener {
            startActivity(
                Intent(this, EditProfileActivity::class.java)
            )
        }

        editProfile.setOnClickListener {

            startActivity(
                Intent(this, EditProfileActivity::class.java)
            )
        }

        // PIN
        pinRow.setOnClickListener {

            startActivity(
                Intent(this, PinActivity::class.java)
            )
        }

        // BIOMETRIC
        biometricRow.setOnClickListener {

            startActivity(
                Intent(this, BiometricActivity::class.java)
            )
        }

        // ACCESSIBILITY & APPEARANCE
        accessibilityRow.setOnClickListener {

            startActivity(
                Intent(this, AccessibilityActivity::class.java)
            )
        }

        // CHANGE PASSWORD
        changePassword.setOnClickListener {

            startActivity(
                Intent(this, ChangePasswordActivity::class.java)
            )
        }

        // LOG OUT
        logout.setOnClickListener {

            val preferences = getSharedPreferences(
                "LowkeyUser",
                MODE_PRIVATE
            )

            preferences.edit()
                .putBoolean("isLoggedIn", false)
                .apply()

            val intent = Intent(
                this,
                MainActivity::class.java
            )

            intent.flags =
                Intent.FLAG_ACTIVITY_NEW_TASK or
                        Intent.FLAG_ACTIVITY_CLEAR_TASK

            startActivity(intent)
            finish()
        }
    }

    override fun onResume() {
        super.onResume()
        if (::profileName.isInitialized) {
            refreshProfileUi()
        }
    }

    private fun refreshProfileUi() {
        val preferences = getSharedPreferences(
            "LowkeyUser",
            MODE_PRIVATE
        )

        val name =
            preferences.getString("name", "User")

        val email =
            preferences.getString("email", "Not available")

        profileName.text = name
        profileEmail.text = email

        detailName.text = name
        detailEmail.text = email

        val isDark = ThemeManager.isDarkMode(this)
        accessibilitySummary.setText(
            if (isDark) {
                R.string.accessibility_row_subtitle_dark
            } else {
                R.string.accessibility_row_subtitle_light
            }
        )
    }
}
