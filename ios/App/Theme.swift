import SwiftUI

struct ChatPalette {
    let userBg: Color
    let userFg: Color
    let userLabel: Color
    let assistantBg: Color
    let assistantFg: Color
    let assistantLabel: Color
    let tool: Color
}

enum Theme {
    static let gold = Color(red: 215 / 255, green: 181 / 255, blue: 109 / 255)
    static let goldDark = Color(red: 196 / 255, green: 160 / 255, blue: 74 / 255)

    static func chatPalette(night: Bool) -> ChatPalette {
        if night {
            return ChatPalette(
                userBg: Color(red: 58 / 255, green: 50 / 255, blue: 32 / 255),
                userFg: Color(red: 246 / 255, green: 237 / 255, blue: 212 / 255),
                userLabel: gold,
                assistantBg: Color(red: 28 / 255, green: 36 / 255, blue: 48 / 255),
                assistantFg: Color(red: 232 / 255, green: 234 / 255, blue: 223 / 255),
                assistantLabel: Color(red: 138 / 255, green: 160 / 255, blue: 184 / 255),
                tool: Color(red: 139 / 255, green: 145 / 255, blue: 131 / 255)
            )
        }
        return ChatPalette(
            userBg: Color(red: 232 / 255, green: 214 / 255, blue: 160 / 255),
            userFg: Color(red: 44 / 255, green: 38 / 255, blue: 24 / 255),
            userLabel: Color(red: 138 / 255, green: 106 / 255, blue: 30 / 255),
            assistantBg: Color(red: 238 / 255, green: 242 / 255, blue: 246 / 255),
            assistantFg: Color(red: 44 / 255, green: 38 / 255, blue: 24 / 255),
            assistantLabel: Color(red: 74 / 255, green: 101 / 255, blue: 128 / 255),
            tool: Color(red: 122 / 255, green: 114 / 255, blue: 100 / 255)
        )
    }

    static func simplePalette(night: Bool) -> SimplePalette {
        if night {
            return SimplePalette(
                bgTop: Color(red: 10 / 255, green: 16 / 255, blue: 14 / 255),
                bgMid: Color(red: 18 / 255, green: 26 / 255, blue: 22 / 255),
                bgBottom: Color(red: 7 / 255, green: 11 / 255, blue: 9 / 255),
                brand: Color(red: 65 / 255, green: 242 / 255, blue: 160 / 255),
                muted: Color(red: 90 / 255, green: 122 / 255, blue: 104 / 255),
                grille: Color(red: 30 / 255, green: 51 / 255, blue: 40 / 255),
                ring: Color(red: 42 / 255, green: 64 / 255, blue: 52 / 255),
                pttFace: Color(red: 26 / 255, green: 46 / 255, blue: 36 / 255),
                pttIdle: Color(red: 12 / 255, green: 18 / 255, blue: 16 / 255),
                pttActive: Color(red: 12 / 255, green: 130 / 255, blue: 88 / 255),
                pttActiveRing: Color(red: 6 / 255, green: 64 / 255, blue: 40 / 255),
                pttBusy: Color(red: 36 / 255, green: 48 / 255, blue: 40 / 255),
                micIcon: Color(red: 200 / 255, green: 230 / 255, blue: 212 / 255),
                logBg: Color(red: 5 / 255, green: 8 / 255, blue: 6 / 255).opacity(0.8),
                logFg: Color(red: 200 / 255, green: 230 / 255, blue: 212 / 255)
            )
        }
        return SimplePalette(
            bgTop: Color(red: 230 / 255, green: 236 / 255, blue: 234 / 255),
            bgMid: Color(red: 216 / 255, green: 226 / 255, blue: 222 / 255),
            bgBottom: Color(red: 238 / 255, green: 244 / 255, blue: 241 / 255),
            brand: Color(red: 10 / 255, green: 107 / 255, blue: 74 / 255),
            muted: Color(red: 90 / 255, green: 110 / 255, blue: 102 / 255),
            grille: Color(red: 168 / 255, green: 188 / 255, blue: 180 / 255),
            ring: Color(red: 138 / 255, green: 164 / 255, blue: 152 / 255),
            pttFace: Color(red: 196 / 255, green: 216 / 255, blue: 206 / 255),
            pttIdle: Color(red: 176 / 255, green: 200 / 255, blue: 188 / 255),
            pttActive: Color(red: 12 / 255, green: 130 / 255, blue: 88 / 255),
            pttActiveRing: Color(red: 10 / 255, green: 107 / 255, blue: 74 / 255),
            pttBusy: Color(red: 154 / 255, green: 176 / 255, blue: 164 / 255),
            micIcon: Color(red: 14 / 255, green: 26 / 255, blue: 20 / 255),
            logBg: Color(red: 247 / 255, green: 250 / 255, blue: 248 / 255).opacity(0.93),
            logFg: Color(red: 14 / 255, green: 26 / 255, blue: 20 / 255)
        )
    }
}

struct SimplePalette {
    let bgTop: Color
    let bgMid: Color
    let bgBottom: Color
    let brand: Color
    let muted: Color
    let grille: Color
    let ring: Color
    let pttFace: Color
    let pttIdle: Color
    let pttActive: Color
    let pttActiveRing: Color
    let pttBusy: Color
    let micIcon: Color
    let logBg: Color
    let logFg: Color
}
