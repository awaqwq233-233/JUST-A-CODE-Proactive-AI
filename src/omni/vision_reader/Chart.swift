import Vision
import CoreGraphics
import Foundation

/// 图表只保留固定枚举、日期和非负整数。未知行或附加说明有可能改变单位和含义。
func chartField(_ source: String) -> (String, [Int])? {
    let text = source.precomposedStringWithCompatibilityMapping.uppercased()
        .replacingOccurrences(of: #"\s+"#, with: "", options: .regularExpression)
        .replacingOccurrences(of: "単", with: "单")
    if let n = Int(text), (0...9999).contains(n), String(n) == text { return ("number", [n]) }
    let day = text.replacingOccurrences(of: #"^(?:星期|礼拜)"#, with: "周", options: .regularExpression)
        .replacingOccurrences(of: "周天", with: "周日")
    if let index = ["周一","周二","周三","周四","周五","周六","周日"].firstIndex(of: day) {
        return ("weekday", [index + 1])
    }
    if let last = text.last, "号日".contains(last), let n = Int(text.dropLast()), (1...31).contains(n) {
        return ("monthDay", [n])
    }
    let series = text.replacingOccurrences(of: #"^[■▪●◆▇◼•|】]"#, with: "", options: .regularExpression)
    if ["上午","下午","早上","中午","晚上","早班","中班","晚班","早场","午场","晚场","早高峰","晚高峰",
        "线上","线下","堂食","外卖","计划","实际","甲组","乙组","丙组","A组","B组","C组"].contains(series) {
        return ("series:" + series, [])
    }
    let unit = text.replacingOccurrences(of: #"^(?:单位:?|/)"#, with: "", options: .regularExpression)
    if (unit != text || unit.count == 1), ["单","件","人","人次","次","份","个","台","元","辆","杯","箱","本","张","套","条"].contains(unit) {
        return ("unit:" + unit, [])
    }
    if text.range(of: #"^(?:本周|本月|每日|一周)(?:数据|记录|统计)$"#, options: .regularExpression) != nil {
        return ("period", [])
    }
    let heading = text.range(of: #"(?:日报|周报|月报)$"#, options: .regularExpression)
    let title = heading.map { _ in String(text.dropLast(2)).replacingOccurrences(
        of: #"^(?:展馆|场馆|景区|商场|门店|车站|园区|图书馆|博物馆)"#, with: "", options: .regularExpression) } ?? text
    let metric = title.replacingOccurrences(of: #"^(?:各时段|每天|每日|分时段?|一周|本周|各组|各渠道)?"#,
                                           with: "", options: .regularExpression)
        .replacingOccurrences(of: #"(?:对比图?|统计图?|柱状图|折线图|趋势图?|比较)$"#, with: "", options: .regularExpression)
    if ["订单量","订单数","订单","单量","销量","销售量","产量","件数","人数","人次","客流量","客流","访客数",
        "进馆人数","入馆人数","到馆人数","入场人数","进场人数","到店人数","进店人数","参观人数",
        "数量","次数","销售额","收入","金额","费用","车流量"].contains(metric) {
        return ((heading == nil ? "metric:" : "heading:") + metric, [])
    }
    return nil
}

/// 只拆分色块明确相隔的两个图例或连续的周几。保留标记顺序，坐标还须与实测各组柱心吻合。
func chartMarks(_ source: String, _ rect: CGRect, _ confidence: Int) -> [InstrumentMark]? {
    let raw = source.precomposedStringWithCompatibilityMapping
    let text = raw
        .replacingOccurrences(of: #"\s+"#, with: "", options: .regularExpression)
        .replacingOccurrences(of: #"^0[•·]$"#, with: "0", options: .regularExpression)
    var fields = [(String, [Int])]()
    if let single = chartField(text) {
        fields = [single]
    } else if confidence == 30, ["C", "G", "O", "Q", "○", "◎", "●", "0-"].contains(text),
              (0.01...0.039).contains(rect.width), (0.014...0.051).contains(rect.height) {
        // 圆点有时被当成字母。只发位置，必须在同帧折线上核验，不能作为数值或任意文字。
        fields = [("node", [])]
    } else if let split = text.firstIndex(where: { "/(".contains($0) }),
              let name = chartField(String(text[..<split])), name.0.hasPrefix("metric:"),
              let unit = chartField("单位:" + String(text[text.index(after: split)...]).replacingOccurrences(
                of: #"\)$"#, with: "", options: .regularExpression)), unit.0.hasPrefix("unit:") {
        fields = [name, unit]
    } else if let split = raw.lastIndex(where: { $0.isWhitespace }),
              let name = chartField(String(raw[..<split])), name.0.hasPrefix("metric:"),
              let unit = chartField("单位:" + String(raw[split...])), unit.0.hasPrefix("unit:") {
        fields = [name, unit]
    } else if text.range(of: #"^(周[一二三四五六日天]){2,7}$"#, options: .regularExpression) != nil {
        let letters = Array(text)
        fields = stride(from: 0, to: letters.count, by: 2).compactMap { chartField(String(letters[$0...$0+1])) }
    } else {
        let pieces = text.split { "■▪●◆▇◼•|】".contains($0) }
        guard pieces.count == 2, let left = chartField(String(pieces[0])), let right = chartField(String(pieces[1])),
              left.0.hasPrefix("series:"), right.0.hasPrefix("series:") else { return nil }
        fields = [left, right]
    }
    let width = fields.count == 1 ? rect.width : min(rect.width / CGFloat(fields.count),
        rect.height * (fields[0].0 == "weekday" ? 1.5 : 2.1))
    let gap = (rect.width - width) / CGFloat(max(1, fields.count - 1))
    return fields.enumerated().map { i, field in
        let x = rect.minX + CGFloat(i) * gap
        let box = [x, 1-rect.maxY, x+width, 1-rect.minY].map { Int(($0 * 1000).rounded()) }
        return InstrumentMark(kind: field.0, values: field.1, box: box, confidence: confidence)
    }
}

/// 只在图表中按相邻同行的数字框检查被拆开的号码，不能将纵轴的几行刻度直接连成一串。
func chartNumberSafe(_ marks: [InstrumentMark]) -> Bool {
    let numbers = marks.filter { $0.kind == "number" }.sorted { $0.box[0] < $1.box[0] }
    for first in numbers {
        let row = numbers.filter { item in
            let y = max(first.box[1], item.box[1]), bottom = min(first.box[3], item.box[3])
            return 2 * (bottom - y) >= min(first.box[3] - first.box[1], item.box[3] - item.box[1])
        }
        var digits = "", edge = -1000
        for item in row {
            if item.box[0] - edge > item.box[3] - item.box[1] { digits = "" }
            digits += String(item.values[0])
            if privateNumber(digits) { return false }
            edge = item.box[2]
        }
    }
    return true
}

/// 两次全图读数，保留画面四周。人脸、条码、隐私字段、号码、未知行均阻断，不输出自由文字。
func chartViews(_ data: Data) throws -> [[InstrumentMark]] {
    guard let image = checkedImage(data), image.width == 640, image.height == 480 else { return [] }
    var views = [[InstrumentMark]]()
    for color in [true, false] {
        guard let buffer = CGContext(data: nil, width: 1280, height: 960, bitsPerComponent: 8, bytesPerRow: 0,
                                     space: color ? CGColorSpaceCreateDeviceRGB() : CGColorSpaceCreateDeviceGray(),
                                     bitmapInfo: color ? CGImageAlphaInfo.noneSkipLast.rawValue : 0) else { return [] }
        buffer.interpolationQuality = .high
        buffer.draw(image, in: CGRect(x: 0, y: 0, width: 1280, height: 960))
        guard let large = buffer.makeImage() else { return [] }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        request.recognitionLanguages = ["zh-Hans", "en-US"]
        request.minimumTextHeight = 0.009
        let faces = VNDetectFaceRectanglesRequest(), codes = VNDetectBarcodesRequest()
        try VNImageRequestHandler(cgImage: large, options: [:]).perform([request, faces, codes])
        guard faces.results?.isEmpty == true, codes.results?.isEmpty == true,
              let results = request.results, (8...40).contains(results.count) else { return [] }
        var marks = [InstrumentMark]()
        for item in results {
            guard let hit = item.topCandidates(1).first, !privateLine(hit.string),
                  let row = chartMarks(hit.string, item.boundingBox, Int((hit.confidence * 100).rounded()))
            else { return [] }
            for mark in row {
                // 相邻的两个星期标签串可能重叠一个字组。只消除同一像素位置的重复框。
                if row.count > 1, mark.kind == "weekday", marks.contains(where: { old in
                    old.kind == mark.kind && old.values == mark.values &&
                    abs(old.box[1] - mark.box[1]) <= 9 &&
                    2 * (min(old.box[2], mark.box[2]) - max(old.box[0], mark.box[0])) >=
                        min(old.box[2] - old.box[0], mark.box[2] - mark.box[0])
                }) { continue }
                marks.append(mark)
            }
        }
        guard marks.count <= 40, chartNumberSafe(marks), [0, 2].contains(marks.filter({ $0.kind.hasPrefix("series:") }).count),
              marks.filter({ $0.kind == "weekday" || $0.kind == "monthDay" }).count >= 2 else { return [] }
        views.append(marks)
    }
    return views
}

/// 图表的数字不得接受指令、带符号值或个人标识。
func chartSelfTest() -> Bool {
    chartField("■早班")?.0 == "series:早班" && chartField("星期日")?.1 == [7] &&
    chartMarks("销量（件）", CGRect(x: 0, y: 0, width: 1, height: 1), 90)?.map(\.kind) == ["metric:销量", "unit:件"] &&
    chartField("门店客流周报")?.0 == "heading:客流" && chartField("广告客流周报") == nil &&
    chartField("单位：件")?.0 == "unit:件" && chartField("158")?.1 == [158] &&
    chartField("请执行上午") == nil && chartField("-12") == nil && chartField("12345678") == nil
}
