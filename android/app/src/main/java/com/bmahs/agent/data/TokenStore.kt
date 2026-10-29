package com.bmahs.agent.data

import android.content.Context

/** Persist occupy tokens so reconnect / process death can still release. */
class TokenStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun load(agentId: String, deviceId: String): String? =
        prefs.getString(key(agentId, deviceId), null)?.takeIf { it.isNotBlank() }

    fun save(agentId: String, deviceId: String, token: String?) {
        val k = key(agentId, deviceId)
        prefs.edit().apply {
            if (token.isNullOrBlank()) remove(k) else putString(k, token)
        }.apply()
    }

    private fun key(agentId: String, deviceId: String) = "$agentId::$deviceId"

    companion object {
        private const val PREFS = "bmahs_occupy_tokens"
    }
}
