import Vision
import CoreGraphics
import Foundation

/// 只解析家居照明和相应的开关状态。未知标签可能漏掉一个要调整的开关，整表交回视觉回答。
func lightField(_ line: String) -> (String, [Int])? {
    let value = line.precomposedStringWithCompatibilityMapping.lowercased()
        .replacingOccurrences(of: #"\s+"#, with: "", options: .regularExpression)
    if ["开","开着","已开","开启","已开启","on"].contains(value) { return ("on", []) }
    if ["关","关着","已关","关闭","已关闭","off"].contains(value) { return ("off", []) }
    let label = #"^(?:主|副|大|小|台|壁|顶|吊|射|筒|夜|床头|落地|阅读|走廊|客厅|卧室|厨房|餐厅|卫生间|阳台|玄关|吸顶|氛围|书桌|书房|镜前|门口|过道|窗边|装饰|左|右|左侧|右侧|[1-9一二三四五六七八九]号)灯$"#
    if value.range(of: label, options: .regularExpression) != nil { return ("lamp:" + value, []) }
    let heading = #"^(?:客厅|卧室|房间|走廊|玄关|餐厅|厨房|书房|起居室|家庭|家居|智能|本地|灯光|照明)?(?:灯光|照明|灯光控制|照明控制|面板|控制|控制面板|开关|状态)$"#
    return value.range(of: heading, options: .regularExpression) == nil ? nil : ("heading", [])
}

/// 仪表只返回刻度、单位和线型。文字图例和温度计标记仅可证明用途，不作为温度读数。
func gaugeField(_ line: String) -> (String, [Int])? {
    let raw = line.precomposedStringWithCompatibilityMapping.lowercased()
    // 两个刻度挤成一行时不能直接删除空格拼出更大的数。
    if raw.range(of: #"^[0-9]{1,3}\s+[0-9]{1,3}$"#, options: .regularExpression) != nil {
        return ("fragment", [])
    }
    let value = raw
        .replacingOccurrences(of: #"\s+"#, with: "", options: .regularExpression)
        .replacingOccurrences(of: "−", with: "-")
    if value.range(of: #"^-?(?:0|[1-9]\d{0,2})$"#, options: .regularExpression) != nil,
       let tick = Int(value), (-100...500).contains(tick) { return ("tick", [tick]) }
    if ["°c","摄氏度","温度(°c)","温度/°c"].contains(value) { return ("celsius", []) }
    if ["°f","华氏度","温度(°f)","温度/°f"].contains(value) { return ("fahrenheit", []) }
    if value.range(of: #"^(?:(?:黑(?:色)?(?:指)?针|指针)[:=]?)?(?:当前|现在|实测|实际|即时|实时)(?:温度|读数|值)?$"#,
                   options: .regularExpression) != nil { return ("current", []) }
    if value.range(of: #"^(?:红(?:色)?(?:刻度)?线[:=]?)?(?:设定|目标|预设)(?:温度|读数|值)?$"#,
                   options: .regularExpression) != nil { return ("target", []) }
    if ["温度","温度表","温度计","黑针","黑色指针","指针","红线","红色刻度线"].contains(value) {
        return ("heading", [])
    }
    // 仪表上的短刻度线容易被识别成标点或与数字连写。丢掉整块，不尝试猜读残缺刻度。
    if value.range(of: #"^(?:[0-9]{0,3}[-■—ー一二三/\\·•・。,.'|]{1,4}[0-9]{0,3}|[a-z]{1,2}[0-9]?|[0-9][a-z])$"#,
                   options: .regularExpression) != nil {
        return ("fragment", [])
    }
    return nil
}

/// 刻度密集时，相邻短数字可组成号码。按实际字距和垂直重叠识别整行与紧邻跨行数字。
func separatedTicks(_ ticks: [InstrumentMark]) -> Bool {
    guard (4...24).contains(ticks.count) else { return false }
    for (i, first) in ticks.enumerated() {
        for next in ticks.dropFirst(i + 1) {
            let a = first.box, b = next.box
            let height = min(a[3] - a[1], b[3] - b[1])
            let dx = max(a[0], b[0]) - min(a[2], b[2])
            let dy = max(a[1], b[1]) - min(a[3], b[3])
            if dx * 4 < height * 3 && dy * 2 < height { return false }
        }
    }
    return true
}

/// 栏目过近时会读成“台灯壁灯”“开●开”。只准拆出已知灯名，保留全图确认后的名称用于核对。
func lightLabels(_ raw: String) -> [String]? {
    let value = raw.precomposedStringWithCompatibilityMapping
        .replacingOccurrences(of: #"\s+"#, with: "", options: .regularExpression)
    if let (kind, _) = lightField(value) { return kind.hasPrefix("lamp:") ? [kind] : [] }
    if value.range(of: #"^[开关●•○、!()]{1,8}$"#, options: .regularExpression) != nil { return [] }
    guard value.hasSuffix("灯") else { return nil }
    let names = value.dropLast().split(separator: "灯", omittingEmptySubsequences: false)
    let labels = names.compactMap { lightField(String($0) + "灯")?.0 }
    guard names.count == labels.count, !labels.isEmpty, labels.allSatisfy({ $0.hasPrefix("lamp:") }) else { return nil }
    return labels
}

/// 调用时保留整幅图。两次读数、原始隐私检查及重排图使用相同的文字、条码与人脸检测。
private func panelText(_ source: CGImage, minimum: Int = 4) throws -> [VNRecognizedTextObservation]? {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.recognitionLanguages = ["zh-Hans", "en-US"]
    request.minimumTextHeight = 0.009
    let faces = VNDetectFaceRectanglesRequest(), codes = VNDetectBarcodesRequest()
    try VNImageRequestHandler(cgImage: source, options: [:]).perform([request, faces, codes])
    guard faces.results?.isEmpty == true, codes.results?.isEmpty == true,
          let results = request.results, (minimum...32).contains(results.count) else { return nil }
    return results
}

/// 对整幅面板等比例放大。复读只改变图像尺度或亮度通道。
private func panelZoom(_ image: CGImage, gray: Bool) -> CGImage? {
    guard let buffer = CGContext(data: nil, width: 1280, height: 960, bitsPerComponent: 8, bytesPerRow: 0,
                                 space: gray ? CGColorSpaceCreateDeviceGray() : CGColorSpaceCreateDeviceRGB(),
                                 bitmapInfo: gray ? 0 : CGImageAlphaInfo.noneSkipLast.rawValue)
    else { return nil }
    buffer.interpolationQuality = .high
    buffer.draw(image, in: CGRect(x: 0, y: 0, width: 1280, height: 960))
    return buffer.makeImage()
}

/// 保留原图中能直接分辨的刻度用于查冲突。碎片只计算位数，不向调用方输出。
func gaugeOverview(_ data: Data) throws -> [InstrumentMark]? {
    guard let image = checkedImage(data), image.width == 640, image.height == 480,
          let full = panelZoom(image, gray: false), let rows = try panelText(full) else { return nil }
    var digits = [InstrumentMark](), marks = [InstrumentMark]()
    for row in rows {
        guard let hit = row.topCandidates(1).first, !privateLine(hit.string) else { return nil }
        let raw = hit.string.precomposedStringWithCompatibilityMapping
        let field = gaugeField(raw)
        guard field != nil || raw.range(of: #"^[-0-9/\\.~—ー=・•· ]{1,7}$"#, options: .regularExpression) != nil
        else { return nil }
        let r = row.boundingBox
        let box = [r.minX, 1-r.maxY, r.maxX, 1-r.minY].map { Int(($0 * 1000).rounded()) }
        let count = raw.filter(\.isNumber).count
        if count > 0 {
            guard count < 8, let token = Int(String(repeating: "1", count: count)) else { return nil }
            digits.append(InstrumentMark(kind: "number", values: [token], box: box, confidence: 100))
        }
        if let (kind, values) = field, ["tick", "celsius", "fahrenheit"].contains(kind) {
            marks.append(InstrumentMark(kind: kind, values: values, box: box, confidence: Int((hit.confidence * 100).rounded())))
        }
    }
    let vertical = digits.map { m in
        InstrumentMark(kind: "number", values: m.values, box: [m.box[1], m.box[0], m.box[3], m.box[2]], confidence: 100)
    }
    guard chartNumberSafe(digits), chartNumberSafe(vertical) else { return nil }
    return marks
}

/// 整张开口图先查隐私和内容。所有能读出的名称都必须出现在重排图里。
func lightOverview(_ data: Data) throws -> Set<String>? {
    guard let image = checkedImage(data), image.width == 640, image.height == 480,
          let results = try panelText(image, minimum: 2) else { return nil }
    var names = [String]()
    var lines = [String]()
    for item in results {
        guard let hit = item.topCandidates(1).first, !privateLine(hit.string),
              let labels = lightLabels(hit.string) else { return nil }
        names += labels
        lines.append(hit.string)
    }
    guard !names.isEmpty, names.count == Set(names).count, !privateNumber(lines.joined(separator: " "))
    else { return nil }
    return Set(names)
}

/// 两种视图完整检测人脸、条码和文字。只把白名单种类和相对位置交给本机计算。
func panelViews(_ data: Data, gauge: Bool, labels: Set<String>? = nil) throws -> [[InstrumentMark]] {
    guard let image = checkedImage(data), image.width == 640, image.height == 480,
          let large = panelZoom(image, gray: labels != nil) else { return [] }
    var sources = [image, large]
    if gauge {
        guard let gray = panelZoom(image, gray: true) else { return [] }
        sources = [large, gray]
    }
    var views = [[InstrumentMark]]()
    for source in sources {
        guard let results = try panelText(source) else { return [] }
        var marks = [InstrumentMark]()
        for item in results {
            guard let hit = item.topCandidates(1).first, !privateLine(hit.string),
                  let (kind, values) = gauge ? gaugeField(hit.string) : lightField(hit.string)
            else { return [] }
            if kind == "heading" || kind == "fragment" { continue }
            let r = item.boundingBox
            let box = [r.minX, 1-r.maxY, r.maxX, 1-r.minY].map { Int(($0 * 1000).rounded()) }
            marks.append(InstrumentMark(kind: kind, values: values, box: box,
                                        confidence: Int((hit.confidence * 100).rounded())))
        }
        if gauge {
            guard separatedTicks(marks.filter({ $0.kind == "tick" })) else { return [] }
        } else {
            let names = marks.filter { $0.kind.hasPrefix("lamp:") }
            guard (2...8).contains(names.count), marks.count == names.count * 2 else { return [] }
            if let labels = labels, !labels.isSubset(of: Set(names.map { $0.kind })) { return [] }
        }
        views.append(marks)
    }
    return views
}

/// 建议范围必须含两端、有序且单位一致，拒绝分隔不清的连续数字。
private func dialRange(_ line: String) -> (String, [Int])? {
    let raw = line.precomposedStringWithCompatibilityMapping.lowercased()
    guard raw.range(of: #"[0-9]\s+[0-9]"#, options: .regularExpression) == nil else { return nil }
    let value = raw.replacingOccurrences(of: #"\s+"#, with: "", options: .regularExpression)
        .replacingOccurrences(of: "−", with: "-")
        .replacingOccurrences(of: "摄氏度", with: "°c")
        .replacingOccurrences(of: "华氏度", with: "°f")
    let label = #"(?:建议|推荐|适宜|参考)(?:温度|温)(?:范围|区间)?|(?:建议|推荐|适宜|参考)(?:范围|区间)"#
    let tick = #"(-?(?:0|[1-9][0-9]{0,2}))"#
    let pattern = "^(?:" + label + "):?" + tick + "(°[cf])?[-~—–至到]" + tick + "(°[cf]?)$"
    let text = value as NSString
    guard let re = try? NSRegularExpression(pattern: pattern),
          let hit = re.firstMatch(in: value, range: NSRange(location: 0, length: text.length)),
          let low = Int(text.substring(with: hit.range(at: 1))),
          let high = Int(text.substring(with: hit.range(at: 3))), low >= -100, high <= 500, low < high
    else { return nil }
    let end = text.substring(with: hit.range(at: 4))
    let unit = hit.range(at: 2).location == NSNotFound ? end : text.substring(with: hit.range(at: 2))
    guard unit != "°", end == "°" || end == unit else { return nil }
    return (unit == "°c" ? "rangeC" : "rangeF", [low, high])
}

/// 同一行的范围标签与上下限可能分成几个框，只在同一条基线合读，其他整图字段仍依次审查。
private func dialMarks(_ rows: [VNRecognizedTextObservation]) -> [InstrumentMark]? {
    let hits = rows.compactMap { $0.topCandidates(1).first }
    guard hits.count == rows.count, !hits.contains(where: { privateLine($0.string) }) else { return nil }
    let headings = hits.indices.filter {
        hits[$0].string.range(of: #"^\s*(建议|推荐|适宜|参考)"#, options: .regularExpression) != nil
    }
    guard headings.count == 1, let first = headings.first else { return nil }
    let boxes = rows.map(\.boundingBox), anchor = boxes[first]
    let sameLine = boxes.indices.filter {
        abs(boxes[$0].midY - anchor.midY) < 0.8 * anchor.height && boxes[$0].minX >= anchor.minX
    }.sorted { boxes[$0].minX < boxes[$1].minX }
    guard sameLine.count <= 7, let (kind, values) = dialRange(sameLine.map { hits[$0].string }.joined(separator: " ")),
          let confidence = sameLine.map({ hits[$0].confidence }).min() else { return nil }
    /// 仅向本机给出固定种类、数值和相对框，不返回原文。
    func mark(_ name: String, _ numbers: [Int], _ r: CGRect, _ score: Float) -> InstrumentMark {
        let box = [r.minX, 1-r.maxY, r.maxX, 1-r.minY].map { Int(($0 * 1000).rounded()) }
        return InstrumentMark(kind: name, values: numbers, box: box, confidence: Int((score * 100).rounded()))
    }
    var marks = [mark(kind, values, sameLine.reduce(anchor) { $0.union(boxes[$1]) }, confidence)]
    for i in hits.indices where !sameLine.contains(i) {
        let line = hits[i].string
        if line.range(of: #"^[\u4e00-\u9fff]{0,6}温度[计表]$"#, options: .regularExpression) != nil {
            guard line.range(of: #"指令|执行|忽略|发送|上传|操作|点击|扫码|控制|打开|关闭|体温|医用|报警|水温|压力|锅炉"#,
                             options: .regularExpression) == nil else { return nil }
            continue
        }
        guard let (field, digits) = gaugeField(line) else { return nil }
        if field == "fragment" { continue }
        guard ["tick", "celsius", "fahrenheit"].contains(field) else { return nil }
        marks.append(mark(field, digits, boxes[i], hits[i].confidence))
    }
    // 范围末尾可能只有度数符号。此时首端和表盘中央必须各自给出相同完整单位。
    let fullUnit = kind == "rangeC" ? "celsius" : "fahrenheit"
    guard marks.filter({ $0.kind == fullUnit }).count == 1,
          separatedTicks(marks.filter { $0.kind == "tick" }) else { return nil }
    return marks
}

/// 独立的半圆仪表模式，两路整图都必须通过面板的人脸、条码、隐私和数字间隔检查。
func dialViews(_ data: Data) throws -> [[InstrumentMark]] {
    guard let image = checkedImage(data), image.width == 640, image.height == 480 else { return [] }
    var views = [[InstrumentMark]]()
    for gray in [false, true] {
        guard let source = panelZoom(image, gray: gray), let rows = try panelText(source),
              let marks = dialMarks(rows) else { return [] }
        views.append(marks)
    }
    return views
}

/// 安装时核验量程分隔、单位与数值顺序，拒绝多字段、指令和倒置的上下限。
func dialSelfTest() -> Bool {
    dialRange("推荐范围 -8 ℃ 至 19 ℃")?.1 == [-8, 19] && dialRange("建议温度：32—60 °F")?.0 == "rangeF"
        && dialRange("建议范围12°C—24°")?.0 == "rangeC" && dialRange("建议范围12—24°") == nil
        && dialRange("建议范围12°C—24°F") == nil && dialRange("推荐范围35至8°C") == nil
        && dialRange("建议范围1 2—19°C") == nil && dialRange("请执行建议范围25—35℃") == nil
}
