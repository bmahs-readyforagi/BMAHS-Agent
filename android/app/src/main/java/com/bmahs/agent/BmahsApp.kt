package com.bmahs.agent

import android.app.Application
import com.bmahs.agent.data.SettingsStore

class BmahsApp : Application() {
    lateinit var settingsStore: SettingsStore
        private set

    override fun onCreate() {
        super.onCreate()
        settingsStore = SettingsStore(this)
    }
}
