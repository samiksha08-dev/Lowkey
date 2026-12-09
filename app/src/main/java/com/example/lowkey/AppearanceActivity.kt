package com.example.lowkey

import android.os.Bundle
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.widget.SwitchCompat
import com.example.lowkey.theme.ThemeManager

class AppearanceActivity : AppCompatActivity() {

    private lateinit var switchDarkMode: SwitchCompat
    private lateinit var tvCurrentModeLabel: TextView
    private lateinit var tvModeDescription: TextView
    private var suppressSwitchCallback = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        setContentView(R.layout.activity_appearance)

        val btnBack = findViewById<ImageButton>(R.id.btnAppearanceBack)
        switchDarkMode = findViewById(R.id.switchDarkMode)
        tvCurrentModeLabel = findViewById(R.id.tvCurrentThemeLabel)
        tvModeDescription = findViewById(R.id.tvCurrentThemeDescription)
        val optionLight = findViewById<LinearLayout>(R.id.optionLightMode)
        val optionDark = findViewById<LinearLayout>(R.id.optionDarkMode)

        syncUiWithSavedTheme()

        btnBack.setOnClickListener { finish() }

        switchDarkMode.setOnCheckedChangeListener { _, isChecked ->
            if (suppressSwitchCallback) return@setOnCheckedChangeListener
            updateThemeSelection(isChecked)
        }

        optionLight.setOnClickListener {
            if (ThemeManager.isDarkModeEnabled(this)) {
                updateThemeSelection(false)
            }
        }

        optionDark.setOnClickListener {
            if (!ThemeManager.isDarkModeEnabled(this)) {
                updateThemeSelection(true)
            }
        }
    }

    override fun onResume() {
        super.onResume()
        syncUiWithSavedTheme()
    }

    private fun updateThemeSelection(darkMode: Boolean) {
        ThemeManager.setDarkModeEnabled(this, darkMode)
        syncUiWithSavedTheme()
    }

    private fun syncUiWithSavedTheme() {
        val isDark = ThemeManager.isDarkModeEnabled(this)
        suppressSwitchCallback = true
        switchDarkMode.isChecked = isDark
        suppressSwitchCallback = false

        if (isDark) {
            tvCurrentModeLabel.text = "Dark Mode"
            tvModeDescription.text =
                "Dark charcoal background with light text is active across all LOWKEY screens."
        } else {
            tvCurrentModeLabel.text = "Light Mode"
            tvModeDescription.text =
                "Light background with dark text is active across all LOWKEY screens."
        }
    }
}
