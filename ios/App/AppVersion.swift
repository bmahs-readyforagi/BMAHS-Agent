import Foundation

enum AppVersion {
    /// 营销版本，如 0.1.5
    static var short: String {
        Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "?"
    }

    /// Build 号
    static var build: String {
        Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "?"
    }

    /// 顶栏副标题用：v0.1.5
    static var label: String { "v\(short)" }

    /// 设置「关于」：BMAHS-Agent App  0.1.5  (28)
    static var aboutLine: String {
        "BMAHS-Agent App  \(short)  (\(build))"
    }
}
