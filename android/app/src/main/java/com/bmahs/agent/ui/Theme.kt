package com.bmahs.agent.ui

import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.ui.graphics.Color

val Gold = Color(0xFFD7B56D)
val GoldDark = Color(0xFFC4A04A)

val NightColors = darkColorScheme(
    primary = Gold,
    onPrimary = Color(0xFF1B1408),
    background = Color(0xFF12141A),
    onBackground = Color(0xFFE8EADF),
    surface = Color(0xFF1A1E26),
    onSurface = Color(0xFFE8EADF),
    surfaceVariant = Color(0xFF161A21),
    onSurfaceVariant = Color(0xFF8B9183),
    secondary = Color(0xFF8AA0B8),
    error = Color(0xFFD45B4A),
    outline = Color(0xFF2A2F38),
)

val DayColors = lightColorScheme(
    primary = GoldDark,
    onPrimary = Color(0xFF1B1408),
    background = Color(0xFFF6F1E6),
    onBackground = Color(0xFF2C2618),
    surface = Color(0xFFEFE8D8),
    onSurface = Color(0xFF2C2618),
    surfaceVariant = Color(0xFFFFFAF0),
    onSurfaceVariant = Color(0xFF7A7264),
    secondary = Color(0xFF4A6580),
    error = Color(0xFFB54032),
    outline = Color(0xFFD4CBB6),
)

data class ChatPalette(
    val userBg: Color,
    val userFg: Color,
    val userLabel: Color,
    val assistantBg: Color,
    val assistantFg: Color,
    val assistantLabel: Color,
    val tool: Color,
)

fun chatPalette(night: Boolean) = if (night) {
    ChatPalette(
        userBg = Color(0xFF3A3220),
        userFg = Color(0xFFF6EDD4),
        userLabel = Color(0xFFD7B56D),
        assistantBg = Color(0xFF1C2430),
        assistantFg = Color(0xFFE8EADF),
        assistantLabel = Color(0xFF8AA0B8),
        tool = Color(0xFF8B9183),
    )
} else {
    ChatPalette(
        userBg = Color(0xFFE8D6A0),
        userFg = Color(0xFF2C2618),
        userLabel = Color(0xFF8A6A1E),
        assistantBg = Color(0xFFEEF2F6),
        assistantFg = Color(0xFF2C2618),
        assistantLabel = Color(0xFF4A6580),
        tool = Color(0xFF7A7264),
    )
}
