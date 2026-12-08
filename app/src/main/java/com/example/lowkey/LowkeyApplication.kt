package com.example.lowkey

import android.app.Application

class LowkeyApplication : Application() {

    override fun onCreate() {
        super.onCreate()
        ThemeManager.applySavedTheme(this)
    }
}
