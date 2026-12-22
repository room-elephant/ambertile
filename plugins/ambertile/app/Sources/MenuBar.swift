import Foundation

/// What the user wants in the menu bar, kept by the app. The panel and the window always show everything.
enum MenuBar {
    enum When: String, CaseIterable {
        case always, high, never

        var title: String {
            switch self {
            case .always: "Always"
            case .high: "From 75%"
            case .never: "Never"
            }
        }

        /// What the user chose for one circle.
        static func chosen(_ setting: String, _ defaults: UserDefaults = .standard) -> When {
            When(rawValue: defaults.string(forKey: setting) ?? "") ?? .always
        }
    }

    static let number = "menubar.number"

    static func showsNumber(_ defaults: UserDefaults = .standard) -> Bool {
        defaults.object(forKey: number) as? Bool ?? true
    }

    static func shown(_ limits: [Limit], _ defaults: UserDefaults = .standard) -> [Limit] {
        limits.filter {
            switch When.chosen($0.setting, defaults) {
            case .always: true
            case .high: ($0.percentage ?? 0) >= 75
            case .never: false
            }
        }
    }
}
