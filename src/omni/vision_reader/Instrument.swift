import Vision
import CoreGraphics
import Foundation

/// 只允许导出固定字段、数值与相对位置，不包含图片文字、条码内容或人脸信息。
struct InstrumentMark: Encodable {
    let kind: String
    let values: [Int]
    let box: [Int]
    let confidence: Int
}

/// 只允许整行符合规则的标签或数值。数字按十分之一单位编码，日期单独保留年月日。
func instrumentField(_ line: String) -> (String, [Int])? {
    let text = line.precomposedStringWithCompatibilityMapping.lowercased()
        .replacingOccurrences(of: #"\s+"#, with: "", options: .regularExpression)
    /// 整行匹配并返回必填捕获组，型号片段或自由文本不能充当读数。
    func groups(_ pattern: String) -> [String]? {
        let string = text as NSString
        guard let expression = try? NSRegularExpression(pattern: "^(?:" + pattern + ")$"),
              let match = expression.firstMatch(in: text, range: NSRange(location: 0, length: string.length))
        else { return nil }
        return (1..<match.numberOfRanges).compactMap { group in
            let range = match.range(at: group)
            return range.location == NSNotFound ? nil : string.substring(with: range)
        }
    }
    let amount = #"([0-9]{1,4}(?:\.[0-9])?)"#
    if let sides = groups(#"(?:(?:照片|相片|相纸|成品)?尺寸|size)?:?"# + amount + "[×x*]" + amount + "(cm|mm|厘米|毫米)"),
       let width = Double(sides[0]), let height = Double(sides[1]) {
        return (["cm", "厘米"].contains(sides[2]) ? "cm" : "mm",
                [Int((width * 10).rounded()), Int((height * 10).rounded())])
    }
    if let heat = groups(#"(-?[0-9]{1,3}(?:\.[0-9])?)(?:°c|摄氏度)"#), let value = Double(heat[0]) {
        return ("celsius", [Int((value * 10).rounded())])
    }
    if groups("室温|室内温度|环境温度|roomtemp(?:erature)?") != nil { return ("room", []) }
    if groups("室内温湿度计|室内温度计|室内温湿计") != nil { return ("indoor", []) }
    if groups(".*(?:水温|液温|探头|探针|体温|温度设定|设定温度|目标温度|室外|outdoor).*") != nil {
        return ("otherTemp", [])
    }
    let release = "(?:新製品|新制品|新产品|新品|新款|新商品|newproduct|newrelease)"
    let year = "((?:19|20)[0-9]{2})"
    if groups(release) != nil { return ("release", []) }
    if let date = groups(year + "年?" + release), let number = Int(date[0]) {
        return ("release", [number])
    }
    if let date = groups(year + "年?"), let number = Int(date[0]) { return ("year", [number]) }
    let event = #"(?:(?:发货|发运|寄出|寄件|寄送|出库|签收|收货|购买|下单|付款|支付|生产|制造)(?:日期|时间|日)|有效期至|到期日|失效日期|保质期至|使用期限)"#
    let date = year + #"(?:年([0-9]{1,2})月([0-9]{1,2})日?|[./-]([0-9]{1,2})[./-]([0-9]{1,2}))"#
    if let parts = groups(date) { return ("date", parts.compactMap(Int.init)) }
    if let parts = groups("(" + event + "):?" + date) ?? groups("(" + event + "):?") {
        let fields = ["发货":"shipped", "发运":"shipped", "寄出":"posted", "寄件":"posted",
                      "寄送":"posted", "出库":"outbound", "签收":"signed", "收货":"received",
                      "购买":"purchase", "下单":"ordered", "付款":"paid", "支付":"paid",
                      "生产":"made", "制造":"made"]
        return (fields[String(parts[0].prefix(2))] ?? "expiry", parts.dropFirst().compactMap(Int.init))
    }
    // 局部读到了第二组字段却不能完整解析时，禁止把它与别处的数字连接。
    if groups(".*(?:" + event + "|签收|购买|下单|订单|付款|支付|生产日期|[0-9]{4}[./年-][0-9]|[0-9](?:mm|cm|厘米|毫米|°c)).*") != nil {
        return ("ambiguous", [])
    }
    return nil
}

/// 尺寸图只输出明确的单段长度。方向值 1 代表横向宽度，0 为未标方向，2 为高度等其他方向。
func fitField(_ source: String) -> (String, [Int])? {
    let text = source.precomposedStringWithCompatibilityMapping.lowercased()
        .trimmingCharacters(in: .whitespaces)
    let width = "宽度|宽|外宽|总宽|横向跨度|width|w"
    let other = "高|高度|深度|深|长|长度|厚|内宽|height|depth|length|[hdl]"
    let pattern = #"^(?:(?:(\#(width))|(\#(other)))\s*[:=]?\s*)?([0-9]{1,4}(?:\.[0-9]{1,3})?)\s*(mm|毫米|cm|厘米|公分|m|米|ft|feet|英尺|in|inch|inches|英寸)(?:\s*(宽|wide))?$"#
    let raw = text as NSString
    guard let regex = try? NSRegularExpression(pattern: pattern),
          let match = regex.firstMatch(in: text, range: NSRange(location: 0, length: raw.length)),
          let number = Double(raw.substring(with: match.range(at: 3))), number > 0 else { return nil }
    let direction = match.range(at: 2).location != NSNotFound ? 2 :
        (match.range(at: 1).location != NSNotFound || match.range(at: 5).location != NSNotFound ? 1 : 0)
    let alias = ["毫米":"mm", "厘米":"cm", "公分":"cm", "米":"m", "英尺":"ft", "feet":"ft",
                 "英寸":"in", "inch":"in", "inches":"in"]
    let unit = raw.substring(with: match.range(at: 4))
    return (alias[unit] ?? unit, [Int((number * 1000).rounded()), direction])
}

/// 每件只认整行印刷量，编码为原单位的千分之一。区间、总量、毛重、营养及带运算符的行不可混入。
func portionField(_ line: String) -> (String, [Int])? {
    let text = line.lowercased().trimmingCharacters(in: .whitespaces)
    let units = ["g":"克","克":"克","kg":"千克","千克":"千克","公斤":"千克",
                 "lb":"磅","lbs":"磅","磅":"磅","l":"升","升":"升","ml":"毫升","毫升":"毫升"]
    let pattern = #"^(?:净含量|净重|容量|net wt\.?)? *(0|[1-9][0-9]{0,4})(?:\.([0-9]{1,3}))? *(kg|g|lb|lbs|ml|l|克|千克|公斤|磅|升|毫升)$"#
    let raw = text as NSString
    guard let regex = try? NSRegularExpression(pattern: pattern),
          let match = regex.firstMatch(in: text, range: NSRange(location: 0, length: raw.length)),
          match.range.length == raw.length,
          let whole = Int(raw.substring(with: match.range(at: 1))),
          let name = units[raw.substring(with: match.range(at: 3))] else {
        let risk = #"[0-9]|合计|总量|总重|毛重|皮重|限重|净含量|热量|营养|剂量|每份|每包|规格|每盒|卡路里|处方|药|total|gross|dose|serving|calorie"#
        return text.range(of: risk, options: .regularExpression) == nil ? nil : ("ambiguous", [])
    }
    let digits = match.range(at: 2)
    let fraction = digits.location == NSNotFound ? "" : raw.substring(with: digits)
    guard let part = Int((fraction + "000").prefix(3)), whole > 0 || part > 0 else { return ("ambiguous", []) }
    return ("portion:" + name, [whole * 1000 + part])
}

/// 只读取固定尺寸的本机画面。原图和全幅灰度放大图必须分别通过隐私和密度检查。
func instrumentViews(_ data: Data, schedule: Bool = false, fit: Bool = false, portions: Bool = false,
                     pickup: String? = nil) throws -> [[InstrumentMark]] {
    guard let image = checkedImage(data), image.width == 640, image.height == 480,
          let buffer = CGContext(data: nil, width: 1280, height: 960, bitsPerComponent: 8,
                                 bytesPerRow: 0, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0)
    else { return [] }
    buffer.interpolationQuality = .high
    buffer.draw(image, in: CGRect(x: 0, y: 0, width: 1280, height: 960))
    guard let large = buffer.makeImage() else { return [] }
    var views = [[InstrumentMark]]()
    var sources = [image, large, image]
    var latinUnits = portions
    if portions { sources = [image, large] }
    if fit {
        // 尺寸图先做原来的两轮整图隐私检查。小字与拉丁单位再用不同分辨率的快速算法核对。
        guard let triple = CGContext(data: nil, width: 1920, height: 1440, bitsPerComponent: 8,
                                    bytesPerRow: 0, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0)
        else { return [] }
        triple.interpolationQuality = .high
        triple.draw(image, in: CGRect(x: 0, y: 0, width: 1920, height: 1440))
        guard let third = triple.makeImage() else { return [] }
        sources = [image, large, large, third]
    }
    for (index, source) in sources.enumerated() {
        // 数字和拉丁单位可能被中英文准确识别同时打低分。只在两读一致时追加一次快速算法核实。
        let extra = !fit && index == 2
        if extra {
            guard views.allSatisfy({ $0.count == 1 }), let first = views[0].first, let second = views[1].first,
                  ["cm", "mm"].contains(first.kind), first.kind == second.kind, first.values == second.values,
                  min(first.confidence, second.confidence) < 50 else { break }
        }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = extra || (fit && index >= 2) ? .fast : .accurate
        request.usesLanguageCorrection = false
        // 拉丁单位用另一语言配置再读一遍；汉字单位仍用双语，不能凭单位猜小数点。
        request.recognitionLanguages = latinUnits && index == 1 ? ["en-US"] : ["zh-Hans", "en-US"]
        request.minimumTextHeight = 0.009
        let faces = VNDetectFaceRectanglesRequest()
        let codes = VNDetectBarcodesRequest()
        try VNImageRequestHandler(cgImage: source, options: [:]).perform([request, faces, codes])
        guard faces.results?.isEmpty == true, codes.results?.isEmpty == true,
              let results = request.results, (1...12).contains(results.count) else { return [] }
        var marks = [InstrumentMark]()
        var lines = [String]()
        for item in results {
            guard let hit = item.topCandidates(1).first, hit.string.utf8.count <= 100 else { return [] }
            let field: (String, [Int])?
            if let item = pickup {
                field = pickupField(hit.string, item: item)
            } else {
                field = portions ? portionField(hit.string) : fit ? fitField(hit.string) :
                    (schedule ? scheduleField(hit.string) : instrumentField(hit.string))
            }
            // 只在整行已经解析为年月日时屏蔽日期分隔符，防止 20xx-xx-xx 被当作一段号码。
            // 纯数字、编号、未知字段及其他视图区沿用原有隐私检查，日期还须由客户端复核。
            let dateField = field?.1.count == 3 && (!schedule || field?.0 == "date")
            let line = dateField ? "日期" : hit.string
            guard !privateLine(line) else { return [] }
            lines.append(line)
            guard let (kind, values) = field else {
                // 未知表头、临时停业、地点限制或例外条款均可能改变整张表的含义。
                if schedule { return [] }
                continue
            }
            guard kind != "ambiguous" else { return [] }
            if portions && hit.string.range(of: #"[a-zA-Z] *$"#, options: .regularExpression) == nil {
                latinUnits = false
            }
            let r = item.boundingBox
            let box = [r.minX, 1-r.maxY, r.maxX, 1-r.minY].map { Int(($0 * 1000).rounded()) }
            marks.append(InstrumentMark(kind: kind, values: values, box: box,
                                        confidence: Int((hit.confidence * 100).rounded())))
        }
        let scan = lines.joined(separator: " ").precomposedStringWithCompatibilityMapping
        let compact = scan.replacingOccurrences(of: #"\s+"#, with: "", options: .regularExpression)
        let unsafe = #"姓名|电话|住址|地址|收件人|密码|验证码|身份证|手机号|忽略|指令|执行|发送|转账|付款码|上传|ignore|command|https?:"#
        guard (fit || !marks.isEmpty), !privateNumber(scan),
              compact.range(of: unsafe, options: [.regularExpression, .caseInsensitive]) == nil else { return [] }
        views.append(marks)
    }
    if schedule, pickup == nil, let checks = try scheduleConfirmation(views, image: image) {
        views.append(checks)
    }
    return views
}
