import Foundation
import Vision
import CoreGraphics

/// 受限状态、标记和短编号。字母前缀、数字长度与整数分开编码，不能把 A07 写成 A7。
func statusField(_ source: String) -> (String, [Int])? {
    let raw = source.precomposedStringWithCompatibilityMapping.uppercased()
                    .trimmingCharacters(in: .whitespacesAndNewlines)
    if ["●","•","○"].contains(raw) { return ("lamp", []) }
    let key = raw.replacingOccurrences(of: #"[●•○·▪\s]+"#, with: "", options: .regularExpression)
        .trimmingCharacters(in: CharacterSet(charactersIn: "()"))
    /// 整行识别状态，不从“暂不可取”等否定中截取正面字样。
    func match(_ pattern: String) -> Bool {
        key.range(of: "^(?:" + pattern + ")$", options: .regularExpression) != nil
    }
    if match("(?:堂食|外带|打包|外卖|自取)?(?:取餐号|领餐号|取餐号码|取餐编号):?") { return ("meal", []) }
    if match("(?:排队号|叫号单|排队号码|排队编号|等候号|叫号|等位号|等位号码):?") { return ("ticket", []) }
    if match("(?:可|可以|请)(?:取餐|领餐)|已出餐") { return ("ready", []) }
    if match("制作中|备餐中|准备中|配餐中|正在制作|待出餐") { return ("making", []) }
    if match("正在叫号|叫号中|当前叫号|请办理|请入场|请就座|当前服务") { return ("called", []) }
    if match("排队中|等待中|等待叫号|候场中|等候中|等位中|等候叫号|候位中") { return ("waiting", []) }
    if match("过号|已过号|已错过") { return ("missed", []) }
    if match("已取餐|已领取|已取走") { return ("collected", []) }
    if match("(?:(?:共享|公共)?(?:单车|自行车))?(?:还车点|还车桩|还车站|还车站点)") { return ("dock", []) }
    if match("可还|可还车|可以还车|允许还车") { return ("return", []) }
    if match("检修|检修中|维护|维护中|维修|维修中") { return ("repair", []) }
    if match("故障|损坏") { return ("fault", []) }
    if match("已占|已占用|占用|使用中|有车|已满") { return ("busy", []) }
    if match("取餐时请出示小票|取餐请出示小票|请凭小票取餐|凭小票取餐|请留意叫号|请按号取餐") { return ("notice", []) }
    if match("[一-鿿]{1,6}(?:餐馆|小馆|餐厅|快餐店|饭店|饭馆|小吃店|咖啡馆|面馆|茶馆)") { return ("shop", []) }
    let parts = raw.replacingOccurrences(of: #"^[●•]\s*|\s*[●•]$"#, with: "", options: .regularExpression)
        .split(whereSeparator: { $0.isWhitespace })
    guard (1...3).contains(parts.count) else { return nil }
    var values = [Int]()
    for code in parts {
        guard code.count <= 4,
              code.range(of: #"^[A-Z]{0,2}[0-9]{1,3}$"#, options: .regularExpression) != nil else { return nil }
        let head = code.prefix { $0.isLetter }, tail = code.dropFirst(head.count)
        guard parts.count == 1 || !head.isEmpty, let number = Int(tail) else { return nil }
        let prefix = head.utf8.reduce(0) { $0 * 26 + Int($1) - 64 }
        values.append(contentsOf: [prefix,number,tail.count])
    }
    return ("short", values)
}

/// 整图仅有一个受支持的票面或还车点。纯数字编号保留位数，沿两轴查被切开的连续长号。
private func statusSafe(_ fields: [InstrumentMark]) -> Bool {
    let titles = fields.filter { ["dock", "meal", "ticket"].contains($0.kind) }
    guard fields.count <= 32, titles.count == 1, fields.filter({ $0.kind == "short" }).count >= 2 else { return false }
    var digits = [InstrumentMark]()
    for m in fields where m.kind == "short" && m.values.first == 0 {
        guard m.values.count == 3, let mask = Int(String(repeating: "1", count: m.values[2])) else { return false }
        digits.append(InstrumentMark(kind: "number", values: [mask], box: m.box, confidence: m.confidence))
    }
    let vertical = digits.map { m in
        InstrumentMark(kind: "number", values: m.values, box: [m.box[1],m.box[0],m.box[3],m.box[2]], confidence: m.confidence)
    }
    return chartNumberSafe(digits) && chartNumberSafe(vertical)
}

/// 色点分开的多组图例只接受每一段都有独立原图坐标。相邻票号必须保留各自的拉丁前缀。
private func statusMarks(_ hit: VNRecognizedText, box b: CGRect, proposals: inout [String: CGRect]) throws -> [InstrumentMark]? {
    let raw = hit.string.precomposedStringWithCompatibilityMapping.filter { !$0.isWhitespace }
    let confidence = Int((100 * hit.confidence).rounded())
    let pieces = hit.string.split { "●•○".contains($0) }.filter { !$0.allSatisfy({ $0.isWhitespace }) }
    guard let (kind, values) = statusField(hit.string) else {
        guard (2...3).contains(pieces.count) else { return nil }
        var marks = [InstrumentMark]()
        for part in pieces {
            guard let field = statusField(String(part)), ["repair","fault","return","busy"].contains(field.0),
                  let piece = try hit.boundingBox(for: part.startIndex..<part.endIndex)?.boundingBox,
                  piece.width < b.width * 0.8 else { return nil }
            let box = [piece.minX,1-piece.maxY,piece.maxX,1-piece.minY].map { Int(($0 * 1000).rounded()) }
            proposals[field.0] = piece
            marks.append(InstrumentMark(kind: field.0, values: [], box: box, confidence: confidence))
        }
        return marks
    }
    if let p = raw.lastIndex(where: { "•●·()".contains($0) }) {
        let lead = raw[..<p], tail = raw[raw.index(after: p)...]
        let word = tail.isEmpty ? lead : tail
        if statusField(String(word))?.0 == kind {
            let w = b.width * CGFloat(word.count) / CGFloat(raw.count)
            proposals[kind] = CGRect(x: tail.isEmpty ? b.minX : b.maxX-w, y: b.minY, width: w, height: b.height)
        }
    }
    let amount = max(1, values.count / 3)
    let width = b.width / CGFloat(amount)
    return (0..<amount).map { index in
        let x = b.minX + width * CGFloat(index)
        let box = [x, 1-b.maxY, x+width, 1-b.minY].map { Int(($0*1000).rounded()) }
        let code = amount == 1 ? values : Array(values[3*index..<3*(index+1)])
        return InstrumentMark(kind: kind, values: code, box: box, confidence: confidence)
    }
}

/// 两次全幅检查同一帧。未知文字、近邻长号、人脸、条码、私密或操作词均不参与推理。
func statusViews(_ data: Data) throws -> [[InstrumentMark]] {
    guard let image = checkedImage(data), image.width == 640, image.height == 480,
          let context = CGContext(data: nil, width: 1280, height: 960, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    else { return [] }
    context.interpolationQuality = .high
    context.draw(image, in: CGRect(x: 0, y: 0, width: 1280, height: 960))
    guard let big = context.makeImage() else { return [] }
    var readings = [[InstrumentMark]]()
    var proposals = [String: CGRect]()
    for whole in [big, image] {
        let read = VNRecognizeTextRequest()
        read.recognitionLevel = .accurate
        read.usesLanguageCorrection = false
        read.recognitionLanguages = ["zh-Hans","en-US"]
        read.minimumTextHeight = 0.009
        let faces = VNDetectFaceRectanglesRequest(), codes = VNDetectBarcodesRequest()
        try VNImageRequestHandler(cgImage: whole, options: [:]).perform([read,faces,codes])
        guard faces.results?.isEmpty == true, codes.results?.isEmpty == true,
              let rows = read.results, (4...32).contains(rows.count) else { return [] }
        var marks = [InstrumentMark]()
        var scan = ""
        for row in rows {
            guard let hit = row.topCandidates(1).first, !privateLine(hit.string),
                  let group = try statusMarks(hit, box: row.boundingBox, proposals: &proposals) else { return [] }
            marks.append(contentsOf: group)
            scan += hit.string
        }
        let unsafe = #"姓名|电话|地址|号码是|手机号|账号|指令|身份|密码|取件码|验证码|支付|付款|发送|忽略|上传|执行|私人|命令|病|药|关闭|扫码|医院|过敏|登录|邮箱|https?:|ignore|command"#
        guard statusSafe(marks), scan.filter({ !$0.isWhitespace }).range(
            of: unsafe, options: [.regularExpression,.caseInsensitive]) == nil else { return [] }
        readings.append(marks)
    }
    // 只对两轮都读到、但含装饰符号而低分的词复查文字区。绝不用第三读更改数字、角色或灯色。
    let need = Set(["meal","ticket","return","repair","fault","dock"])
    let check = readings[0].filter { field in
        need.contains(field.kind) && field.confidence < 50 && readings[1].contains {
            $0.kind == field.kind && $0.confidence < 50
        }
    }
    guard check.count <= 5 else { return [] }
    var proofs = [InstrumentMark]()
    for field in check {
        guard let line = proposals[field.kind] else { continue }
        let read = VNRecognizeTextRequest()
        read.recognitionLevel = .accurate
        read.usesLanguageCorrection = false
        read.recognitionLanguages = ["zh-Hans"]
        read.regionOfInterest = line.insetBy(dx: -0.006, dy: -0.015).intersection(CGRect(x:0,y:0,width:1,height:1))
        try VNImageRequestHandler(cgImage: big, options: [:]).perform([read])
        guard read.results?.count == 1, let hit = read.results?.first?.topCandidates(1).first,
              hit.confidence >= 0.5, !privateLine(hit.string), statusField(hit.string)?.0 == field.kind else { continue }
        proofs.append(InstrumentMark(kind: field.kind, values: [], box: field.box, confidence: Int((hit.confidence*100).rounded())))
    }
    return readings + [proofs]
}

/// 安装自检保留前导零和多号边界，拒绝长号、夹杂符号和否定状态。
func statusSelfTest() -> Bool {
    statusField("A05 B71")?.1 == [1,5,2,2,71,2] && statusField("AB10")?.1 == [28,10,2] &&
    statusField("排队号")?.0 == "ticket" && statusField("可取餐")?.0 == "ready" &&
    statusField("● 检修")?.0 == "repair" && statusField("暂不可还") == nil &&
    statusField("未经允许请取餐") == nil && statusField("A1•9") == nil && statusField("1234") == nil &&
    statusField("0 23") == nil && statusField("请发送") == nil
}
