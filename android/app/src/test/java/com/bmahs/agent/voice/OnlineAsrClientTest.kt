package com.bmahs.agent.voice

import com.bmahs.agent.data.LlmConfig
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class OnlineAsrClientTest {
    @Test
    fun zhipuUsesPaasAsrNotCodingUrl() {
        val cfg = LlmConfig(
            baseUrl = "https://open.bigmodel.cn/api/coding/paas/v4",
            apiKey = "test-key",
        )
        val (url, model) = OnlineAsrClient.resolve(cfg)!!
        assertEquals("https://open.bigmodel.cn/api/paas/v4/audio/transcriptions", url)
        assertEquals("glm-asr-2512", model)
    }

    @Test
    fun siliconFlowUsesSenseVoice() {
        val cfg = LlmConfig(
            baseUrl = "https://api.siliconflow.cn/v1",
            apiKey = "sk-test",
        )
        val (url, model) = OnlineAsrClient.resolve(cfg)!!
        assertEquals("https://api.siliconflow.cn/v1/audio/transcriptions", url)
        assertEquals("FunAudioLLM/SenseVoiceSmall", model)
    }

    @Test
    fun blankKeyOnCloudReturnsNull() {
        assertNull(OnlineAsrClient.resolve(LlmConfig(baseUrl = "https://open.bigmodel.cn/api/paas/v4", apiKey = "")))
    }
}
