package com.example.lowkey

import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.edit
import com.example.lowkey.security.OwnerAuthManager
import com.example.lowkey.theme.ThemeManager

class ProfileActivity : AppCompatActivity() {

    private lateinit var pinStatusView: TextView
    private lateinit var biometricStatusView: TextView
    private lateinit var appearanceStatusView: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_profile)

        val profileName = findViewById<TextView>(R.id.tvProfileName)
        val profileEmail = findViewById<TextView>(R.id.tvProfileEmail)
        val detailName = findViewById<TextView>(R.id.tvDetailName)
        val detailEmail = findViewById<TextView>(R.id.tvDetailEmail)

        val pinRow = findViewById<LinearLayout>(R.id.rowPin)
        val biometricRow = findViewById<LinearLayout>(R.id.rowBiometric)
        val appearanceRow = findViewById<LinearLayout>(R.id.rowAppearance)

        pinStatusView = findViewById(R.id.tvPinStatus)
        biometricStatusView = findViewById(R.id.tvBiometricRowStatus)
        appearanceStatusView = findViewById(R.id.tvAppearanceStatus)

        val preferences = getSharedPreferences(
            OwnerAuthManager.PREFS_NAME,
            MODE_PRIVATE
        )

        val name = preferences.getString("name", "User")
        val email = preferences.getString("email", "Not available")

        profileName.text = name
        profileEmail.text = email
        detailName.text = name
        detailEmail.text = email

        findViewById<TextView>(R.id.profileNavHome).setOnClickListener {
            startActivity(Intent(this, DashboardActivity::class.java))
            finish()
        }

        pinRow.setOnClickListener {
            startActivity(Intent(this, PinActivity::class.java))
        }

        biometricRow.setOnClickListener {
            startActivity(Intent(this, BiometricActivity::class.java))
        }

        appearanceRow.setOnClickListener {
            startActivity(Intent(this, AppearanceActivity::class.java))
        }

        findViewById<Button>(R.id.btnEditProfile).setOnClickListener {
            startActivity(Intent(this, EditProfileActivity::class.java))
        }

        findViewById<Button>(R.id.btnChangePassword).setOnClickListener {
            startActivity(Intent(this, ChangePasswordActivity::class.java))
        }

        findViewById<Button>(R.id.btnLogout).setOnClickListener {
            preferences.edit {
                putBoolean("isLoggedIn", false)
            }

            val intent = Intent(this, MainActivity::class.java)
            intent.flags =
                Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK
            startActivity(intent)
            finish()
        }

        refreshAllStatuses()
    }

    override fun onResume() {
        super.onResume()
        if (::pinStatusView.isInitialized) {
            refreshAllStatuses()
        }
    }

    private fun refreshAllStatuses() {
        pinStatusView.text = if (OwnerAuthManager.hasOwnerPin(this)) {
            "Configured  ›"
        } else {
            "Not set  ›"
        }

        pinStatusView.setTextColor(
            Color.parseColor(
                if (OwnerAuthManager.hasOwnerPin(this)) "#67E8D5"
                else "#FFB4AB"
            )
        )

        biometricStatusView.text = when {
            OwnerAuthManager.isFingerprintUnlockReady(this) -> "Enabled  ›"
            OwnerAuthManager.isBiometricEnabled(this) -> "Unavailable  ›"
            else -> "Not set  ›"
        }

        appearanceStatusView.text =
            if (ThemeManager.isDarkModeEnabled(this)) {
                "Dark Mode  ›"
            } else {
                "Light Mode  ›"
            }
    }
}