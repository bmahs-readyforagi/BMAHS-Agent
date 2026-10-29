import Foundation

/// Persist occupy tokens so reconnect / process death can still release.
public final class TokenStore: @unchecked Sendable {
    private let defaults: UserDefaults
    private let prefix = "bmahs.occupy."

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    public func load(agentId: String, deviceId: String) -> String? {
        let value = defaults.string(forKey: key(agentId: agentId, deviceId: deviceId))
        guard let value, !value.isEmpty else { return nil }
        return value
    }

    public func save(agentId: String, deviceId: String, token: String?) {
        let k = key(agentId: agentId, deviceId: deviceId)
        if let token, !token.isEmpty {
            defaults.set(token, forKey: k)
        } else {
            defaults.removeObject(forKey: k)
        }
    }

    private func key(agentId: String, deviceId: String) -> String {
        "\(prefix)\(agentId)::\(deviceId)"
    }
}
