package com.bmahs.agent.voice

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class WakeWordTest {
    @Test
    fun wakeOnly() {
        assertEquals("", WakeWord.commandAfter("Bella, Bella"))
        assertEquals("", WakeWord.commandAfter("bella bella"))
        assertEquals("", WakeWord.commandAfter("Bella,Bella"))
        assertEquals("", WakeWord.commandAfter("贝拉贝拉"))
        assertEquals("", WakeWord.commandAfter("贝拉 贝拉"))
        assertEquals("", WakeWord.commandAfter("被拉，被拉"))
    }

    @Test
    fun commandInSameUtterance() {
        assertEquals("开灯", WakeWord.commandAfter("bella bella 开灯"))
        assertEquals("把音量调小", WakeWord.commandAfter("Bella,Bella,把音量调小"))
        assertEquals("播放音乐", WakeWord.commandAfter("贝拉 贝拉 播放音乐"))
        assertEquals("打开音箱", WakeWord.commandAfter("  Bella Bella，打开音箱  "))
        assertEquals("开灯", WakeWord.commandAfter("贝 拉 贝 拉 开灯"))
        assertEquals("", WakeWord.commandAfter("贝 拉 贝 拉"))
    }

    @Test
    fun notWake() {
        assertNull(WakeWord.commandAfter("你好"))
        assertNull(WakeWord.commandAfter("贝拉"))
        assertNull(WakeWord.commandAfter("bella"))
        assertNull(WakeWord.commandAfter(""))
        assertNull(WakeWord.commandAfter("[unk]"))
    }
}
