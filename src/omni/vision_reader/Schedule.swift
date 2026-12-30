import Vision
import CoreGraphics
import Foundation

/// 把明确标注的周几、连续范围或枚举转成周一至周日的七位掩码，重叠或反向均拒绝。
func scheduleDays(_ spec: String) -> Int? {
    switch spec {
    case "平日", "工作日": return 31
    case "周末": return 96
    case "每天", "每日": return 127
    default: break
    }
    guard spec.first == "周" else { return nil }
    let names = ["一", "二", "三", "四", "五", "六", "日"]
    var mask = 0
    for block in spec.split(whereSeparator: { "、,和及".contains($0) }) {
        let parts = block.replacingOccurrences(of: "周", with: "").components(separatedBy: "-")
        guard (1...2).contains(parts.count), let low = parts.first, let high = parts.last,
              let start = names.firstIndex(of: low), let end = names.firstIndex(of: high), start <= end
        else { return nil }
        for i in start...end {
            guard mask & (1 << i) == 0 else { return nil }
            mask |= 1 << i
        }
    }
    return mask > 0 ? mask : nil
}

/// 只换算明确写出的提前分钟数，不能把钟点、天数或票务提示读成入场条件。
func scheduleLead(_ amount: String) -> Int? {
    if let number = Int(amount), (1...240).contains(number) { return number }
    let digits = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九"]
    if amount == "两" { return 2 }
    if let n = digits.firstIndex(of: amount), n > 0 { return n }
    let pieces = amount.components(separatedBy: "十")
    guard pieces.count == 2,
          let tens = digits.firstIndex(of: pieces[0].isEmpty ? "一" : pieces[0]), tens > 0,
          let ones = digits.firstIndex(of: pieces[1].isEmpty ? "零" : pieces[1]),
          pieces[1] != "零" else { return nil }
    return tens * 10 + ones
}

/// 营业表只发出固定字段、日期、星期和分钟数。所有规则都要求整行可解释。
func scheduleField(_ source: String) -> (String, [Int])? {
    let raw = source.precomposedStringWithCompatibilityMapping
        .replacingOccurrences(of: #"\s+"#, with: "", options: .regularExpression)
        .replacingOccurrences(of: #"[~～—–‐‑‒−ー至到]"#, with: "-", options: .regularExpression)
        .replacingOccurrences(of: "星期", with: "周")
        .replacingOccurrences(of: "礼拜", with: "周")
        .replacingOccurrences(of: "周天", with: "周日")
    let text = raw.hasSuffix(":") ? String(raw.dropLast()) : raw
    let ns = text as NSString
    /// 只收集实际匹配到的分组，不从未知文字截取看似有效的时刻。
    func groups(_ pattern: String) -> [String]? {
        guard let expression = try? NSRegularExpression(pattern: "^(?:" + pattern + ")$"),
              let match = expression.firstMatch(in: text, range: NSRange(location: 0, length: ns.length))
        else { return nil }
        return (1..<match.numberOfRanges).compactMap { i in
            let range = match.range(at: i)
            return range.location == NSNotFound ? nil : ns.substring(with: range)
        }
    }
    let venue = #"(?:阅览室|图书馆|阅读室|游泳馆|展览馆|博物馆|博物院|艺术馆|美术馆|科技馆|文化馆|体育馆|水族馆|公园|景区|服务中心|活动室|咖啡馆|商店|商场|书店|餐厅)"#
    let title = venue + #"?(?:营业|开放|服务|开闭馆|开闭店)(?:时间|时段|日历|时间表|安排)"#
    if groups(title) != nil { return ("sched", []) }
    if groups(title + #"/(?i:(?:OPENING|BUSINESS)?HOURS)"#) != nil { return ("bilingual", []) }
    // 不导出名称。独立场馆名只能放在营业表头之前，例外、命令和限制不视为标题。
    if groups(#"[\u4e00-\u9fff]{1,12}"# + venue) != nil,
       text.range(of: #"请|不|仅|限|临时|假|调整|变更|暂停|活动|例外|闭|停|休|开放|售票|预约|维修|除|另|免费|延期|装修|隐私|进入|取消|名单|分馆|分店"#,
                  options: .regularExpression) == nil {
        return ("venue", [])
    }
    if groups("日期|时段|周|时间|营业日") != nil { return ("axis", []) }
    if groups("(?:开门|开馆|开放|开店|开始营业)(?:时间)?") != nil { return ("begin", []) }
    // 单独的“闭馆”既可能是列标题，也可能表示当天不开放，需在还原行列后区分。
    if groups("闭馆|闭店") != nil { return ("shut", []) }
    if groups("(?:关门|闭馆|闭店|打烊|结束营业)(?:时间)?") != nil { return ("end", []) }
    let entry = #"(?:停止|截止)(?:入场|入馆|进馆|入园|进场|进园)"#
    let limit = #"(?:闭馆|闭园|关门|闭店|打烊|结束营业|结束开放)前"#
    if let match = groups(limit + #"([1-9][0-9]{0,2}|[一二三四五六七八九十两]{1,3})分钟"# + entry),
       let minutes = scheduleLead(match[0]) {
        return ("entryLead", [minutes])
    }
    if groups(limit + "半小时" + entry) != nil { return ("entryLead", [30]) }
    if groups(entry + "(?:时间)?") != nil { return ("entryCut", []) }
    if groups("(?:最后入场|最后入馆|停止售票)(?:时间)?") != nil { return ("cut", []) }
    let rest = "休息|休馆|休店|停业|不开放|闭店休息|暂停营业|公休|全天闭馆"
    if groups(rest) != nil { return ("rest", []) }
    let date = #"((?:19|20)[0-9]{2})(?:年([0-9]{1,2})月([0-9]{1,2})日?|[./-]([0-9]{1,2})[./-]([0-9]{1,2}))"#
    if let fields = groups(date) { return ("date", fields.compactMap(Int.init)) }
    if let fields = groups(#"([0-9]{1,2})月([0-9]{1,2})[日号]"#) { return ("md", fields.compactMap(Int.init)) }
    let day = #"(工作日|平日|周末|每天|每日|周[一二三四五六日](?:[-、,和及]周?[一二三四五六日]){0,6})"#
    if let parts = groups(day), let mask = scheduleDays(parts[0]) { return ("days", [mask]) }
    if let parts = groups(day + ":?(?:闭馆|闭店|" + rest + ")"), let mask = scheduleDays(parts[0]) {
        return ("restDays", [mask])
    }
    /// 时和分均已由整行规则限定，合并各组时间，保持图中的先后顺序。
    func minutes(_ items: [String]) -> [Int] {
        stride(from: 0, to: items.count - 1, by: 2).compactMap { i in
            guard let h = Int(items[i]), let m = Int(items[i + 1]) else { return nil }
            return 60 * h + m
        }
    }
    let clock = #"([0-9]|[01][0-9]|2[0-3]):([0-5][0-9])"#
    if let items = groups(entry + "(?:时间)?:?" + clock) ?? groups(clock + entry) {
        return ("entryCut", minutes(items))
    }
    if let items = groups(clock) { return ("clock", minutes(items)) }
    let segment = clock + "-" + clock
    let slots = segment + "(?:[,、]?" + segment + ")?"
    if let items = groups(slots) { return ("slots", minutes(items)) }
    if let items = groups(day + ":?" + slots), let mask = scheduleDays(items[0]) {
        return ("daySlots", [mask] + minutes(Array(items.dropFirst())))
    }
    return nil
}

/// 只核对两份整表均识别到但均低分的数字时刻、双语表头。快速英文读数不能独立补行或替换任何值。
func scheduleConfirmation(_ views: [[InstrumentMark]], image: CGImage) throws -> [InstrumentMark]? {
    guard views.count == 2, views[0].count == views[1].count,
          views.allSatisfy({ $0.contains { ["sched", "bilingual"].contains($0.kind) } }) else { return nil }
    let weak = views[0].filter { mark in
        mark.confidence < 50 && ["slots", "clock", "bilingual"].contains(mark.kind)
        && views[1].contains { other in
            other.confidence < 50 && other.kind == mark.kind && other.values == mark.values
            && zip(mark.box, other.box).allSatisfy { abs($0 - $1) <= 40 }
        }
    }
    guard !weak.isEmpty else { return nil }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .fast
    request.usesLanguageCorrection = false
    request.recognitionLanguages = ["en-US"]
    request.minimumTextHeight = 0.009
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    guard let results = request.results, (1...12).contains(results.count) else { return nil }
    var checks = [InstrumentMark]()
    var lines = [String]()
    for item in results {
        guard let hit = item.topCandidates(1).first, !privateLine(hit.string) else { return nil }
        lines.append(hit.string)
        guard hit.confidence >= 0.5 else { continue }
        let raw = hit.string.precomposedStringWithCompatibilityMapping
        // 仅作第三读比对。缩略字体的短横线有时只留下空格，两次整表则仍须明确读到分隔符。
        let times = raw.replacingOccurrences(of: #"^(\d{1,2}:\d{2})\s+(\d{1,2}:\d{2})$"#,
                                             with: "$1-$2", options: .regularExpression)
        let field = raw.range(of: #"/\s*(?i:(?:OPENING\s+|BUSINESS\s+)?HOURS)$"#,
                              options: .regularExpression) != nil ? ("bilingual", [Int]()) : scheduleField(times)
        guard let (kind, values) = field else { continue }
        let r = item.boundingBox
        let box = [r.minX, 1-r.maxY, r.maxX, 1-r.minY].map { Int(($0 * 1000).rounded()) }
        guard weak.contains(where: { mark in
            mark.kind == kind && mark.values == values && zip(mark.box, box).allSatisfy { abs($0 - $1) <= 40 }
        }) else { continue }
        checks.append(InstrumentMark(kind: kind, values: values, box: box,
                                     confidence: Int((hit.confidence * 100).rounded())))
    }
    guard checks.count == weak.count, !privateNumber(lines.joined(separator: " ")) else { return nil }
    return checks
}
