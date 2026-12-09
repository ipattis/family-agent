import Foundation

/// User-friendly digest cadence <-> 5-field cron (same rules as the engine's scheduler.py).
public struct Cadence: Equatable, Sendable {
    public enum Preset: String, CaseIterable, Identifiable, Sendable {
        case daily, weekdays, weekly, twiceDaily, custom
        public var id: String { rawValue }
        public var label: String {
            switch self {
            case .daily: "Every day"
            case .weekdays: "Weekdays (Mon–Fri)"
            case .weekly: "Once a week"
            case .twiceDaily: "Twice a day"
            case .custom: "Custom (cron)"
            }
        }
    }

    public static let weekdays = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

    public var preset: Preset
    public var hour: Int
    public var minute: Int
    public var weekday: String
    public var secondHour: Int
    public var custom: String

    public init(preset: Preset = .daily, hour: Int = 7, minute: Int = 0, weekday: String = "sun", secondHour: Int = 17, custom: String = "0 7 * * *") {
        self.preset = preset; self.hour = hour; self.minute = minute
        self.weekday = weekday; self.secondHour = secondHour; self.custom = custom
    }

    /// The cron string to save. Twice-daily shares one minute value across both hours.
    public var cron: String {
        switch preset {
        case .daily: "\(minute) \(hour) * * *"
        case .weekdays: "\(minute) \(hour) * * mon-fri"
        case .weekly: "\(minute) \(hour) * * \(weekday)"
        case .twiceDaily: "\(minute) \(min(hour, secondHour)),\(max(hour, secondHour)) * * *"
        case .custom: custom.trimmingCharacters(in: .whitespaces)
        }
    }

    /// Best-effort reverse mapping for pre-filling the editor; unknown shapes become `.custom`.
    public init(cron: String) {
        self.init(custom: cron)
        let parts = cron.split(separator: " ").map(String.init)
        guard parts.count == 5, let m = Int(parts[0]), parts[2] == "*", parts[3] == "*" else {
            preset = .custom
            return
        }
        let hours = parts[1].split(separator: ",").compactMap { Int($0) }
        guard !hours.isEmpty, hours.count == parts[1].split(separator: ",").count else {
            preset = .custom
            return
        }
        minute = m
        hour = hours[0]
        let dow = parts[4]
        switch (hours.count, dow) {
        case (1, "*"): preset = .daily
        case (1, "mon-fri"): preset = .weekdays
        case (1, let d) where Cadence.weekdays.contains(d): preset = .weekly; weekday = d
        case (2, "*"): preset = .twiceDaily; secondHour = hours[1]
        default: preset = .custom
        }
    }
}
