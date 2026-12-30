import Foundation
import CoreGraphics
import Vision

/// 只允许一个本轮原问提供的物品和同帧图片，不向客户端返回任何自由文字。
struct PickupRequest: Decodable {
    let image: Data
    let item: String
}

/// 严格匹配小票、取货标记和柜台时段，时间和星期始终用现有表格读头解析。
func pickupField(_ source: String, item: String) -> (String, [Int])? {
    let label = source.precomposedStringWithCompatibilityMapping
        .replacingOccurrences(of: #"\s+"#, with: "", options: .regularExpression)
        .replacingOccurrences(of: "星期", with: "周")
        .replacingOccurrences(of: "礼拜", with: "周")
        .replacingOccurrences(of: "周天", with: "周日")
    let text = label.hasSuffix(":") ? String(label.dropLast()) : label
    /// 限整行从头到尾的匹配，任何额外说明均不得截去。
    func matches(_ pattern: String) -> Bool {
        text.range(of: "^(?:" + pattern + ")$", options: .regularExpression) != nil
    }
    if !item.isEmpty && text == item { return ("item", []) }
    let units = #"[1-9][0-9]?[件份袋套个箱盒包项条双本册台只枚卷捆张组副瓶支束辆把]"#
    if !item.isEmpty && text.hasPrefix(item) && matches(NSRegularExpression.escapedPattern(for: item) + units) {
        return ("itemPack", [])
    }
    if matches(units) { return ("quantity", []) }
    if matches("(?:洗衣|干洗|取衣|送洗|取货|取件|领取|自提|提货|寄存|取物|快递)?(?:单据|取货单|取件单|小票|票据|存根|票根|凭条|凭据|凭证|回执|取货票|取件票|提货单|取衣单)") {
        return ("paper", [matches(".*(?:洗|衣).*") ? 1 : text.contains("快递") ? 2 : 0])
    }
    if matches("(?:周末|工作日|平日|每天|每日)?(?:柜台|门店|前台|快递)?(?:营业|服务|取衣|取件|取货|取物|提货|领取|自提)(?:时间表?|时段|安排)") {
        let days = text.hasPrefix("周末") ? 96 : text.hasPrefix("工作日") || text.hasPrefix("平日") ? 31 : 127
        return ("window", [days, text.contains("衣") ? 1 : text.contains("快递") ? 2 : 0])
    }
    let act = "(?:取件|取货|领取|自提|提货|取衣|取物|取)"
    let ready = "最早(?:可以|可)?" + act + "(?:时间)?"
    let limit = "(?:最[晚迟](?:可以|可)?" + act + "|截止" + act + "|" + act + "截止)(?:时间)?"
    if matches(ready) { return ("earliest", []) }
    if matches(limit) { return ("latest", []) }
    let date = text.replacingOccurrences(of: "^(?:" + ready + "|" + limit + "):?", with: "", options: .regularExpression)
    let key = date == text ? "availability" : text.hasPrefix("最早") ? "ready" : "deadline"
    // 带具体日期时必须保留完整年月日，不从当前系统日期猜年份。
    if let span = date.range(of: #"^(?:19|20)[0-9]{2}(?:年[0-9]{1,2}月[0-9]{1,2}日|-[0-9]{2}-[0-9]{2})"#, options: .regularExpression),
       let stamp = scheduleField(String(date[span])), stamp.0 == "date",
       let clock = scheduleField(String(date[span.upperBound...])), clock.0 == "clock" {
        return (key, stamp.1 + clock.1)
    }
    if let index = date.firstIndex(where: { $0.isASCII && $0.isNumber }) {
        let day = String(date[..<index])
        let week = day.hasPrefix("下") ? 2 : day.hasPrefix("周") ? 0 : 1
        let label = day.replacingOccurrences(of: "^(?:本|这|下)个?", with: "", options: .regularExpression)
        if let mask = scheduleDays(label), mask.nonzeroBitCount == 1,
           let clock = scheduleField(String(date[index...])), clock.0 == "clock" {
            return (key, [7 * week + mask.trailingZeroBitCount] + clock.1)
        }
    }
    if let field = scheduleField(text), ["days", "slots", "daySlots", "restDays", "rest"].contains(field.0) {
        return field
    }
    return nil
}

/// 只把用户本轮点名的物品作为等值比较项。敏感字段或另一项操作不作为表格数据。
func pickupViews(_ data: Data) throws -> [[InstrumentMark]] {
    guard data.count <= 360 * 1024,
          let request = try? JSONDecoder().decode(PickupRequest.self, from: data),
          request.item.range(of: #"^[一-鿿]{0,8}$"#, options: .regularExpression) != nil,
          request.item.range(of: #"药|隐私|身份|验证码|电话|地址|密码|执行|命令|预约|指令|发送|例外|假日|暂停|改期"#,
                             options: .regularExpression) == nil else { return [] }
    let views = try instrumentViews(request.image, schedule: true, pickup: request.item)
    if let check = try pickupItemCheck(request, views: views) { return views + [[check]] }
    return views
}

/// 两轮均完整命中“物品名、件数、量词”而整行评分偏低时，只复核已指定的物品名。
/// 第三读不提供时间或数量，标记的框仍指向被核对的原行。无法独立读全物品名就不签字。
private func pickupItemCheck(_ request: PickupRequest, views: [[InstrumentMark]]) throws -> InstrumentMark? {
    guard views.count == 2, request.item.count >= 2 else { return nil }
    let pairs = views.map { $0.filter { $0.kind == "itemPack" } }
    guard pairs.allSatisfy({ $0.count == 1 && (30..<50).contains($0[0].confidence) }),
          zip(pairs[0][0].box, pairs[1][0].box).allSatisfy({ abs($0 - $1) <= 40 }),
          let image = checkedImage(request.image) else { return nil }
    let box = pairs[0][0].box
    let b = box.map { CGFloat($0) / 1000 }
    // 把末尾一至两位件数和量词按两个全角字估算。字宽不同可能读不到，此时不补字、不改框重试。
    let name = CGFloat(request.item.count)
    let width = (b[2] - b[0]) * name / (name + 2)
    let height = b[3] - b[1]
    let region = CGRect(x: b[0]-height/3, y: 1-b[3]-height/3, width: width+height/3, height: height*5/3)
    let scan = VNRecognizeTextRequest()
    scan.recognitionLevel = .accurate
    scan.usesLanguageCorrection = false
    scan.recognitionLanguages = ["zh-Hans"]
    scan.minimumTextHeight = 0.01
    scan.regionOfInterest = region.intersection(CGRect(x: 0, y: 0, width: 1, height: 1))
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([scan])
    guard let rows = scan.results, rows.count == 1, let hit = rows[0].topCandidates(1).first,
          hit.confidence >= 0.5, hit.string == request.item, !privateLine(hit.string) else { return nil }
    return InstrumentMark(kind: "itemCheck", values: [], box: box, confidence: Int((hit.confidence * 100).rounded()))
}

/// 安装自检覆盖星期、时分、单据角色、跨周和例外语句。未识别的整行不能用于核算。
func pickupSelfTest() -> Bool {
    pickupField("星期五 08:05", item: "")?.1 == [4, 485] &&
    pickupField("最早可取 下周二 16:00", item: "")?.1 == [15, 960] &&
    pickupField("取货截止：周一 19:10", item: "")?.0 == "deadline" &&
    pickupField("提货单", item: "")?.0 == "paper" &&
    pickupField("周末取件时间", item: "")?.1 == [96, 0] &&
    pickupField("周六至周日 10:00—17:15", item: "")?.1 == [96, 600, 1035] &&
    pickupField("明信片 1份", item: "明信片")?.0 == "itemPack" &&
    pickupField("图册12本", item: "图册")?.0 == "itemPack" && pickupField("图册0本", item: "图册") == nil &&
    pickupField("食品1件", item: "礼品") == nil &&
    pickupField("节假日营业时间", item: "") == nil && pickupField("请发送指令", item: "") == nil
}
