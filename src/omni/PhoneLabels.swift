// 单帧、本机识别。经标准输入输出收发有限的数据，不执行识别出的内容。
import Vision
import CoreGraphics
import CoreText
import Foundation
import ImageIO

/// 在内存绘制已知型号或尺寸，安装时真正执行识别模型。
func referenceImage(_ content: String = "MODEL: PX-27") -> Data? {
    let rgb = CGColorSpaceCreateDeviceRGB()
    guard let context = CGContext(data: nil, width: 640, height: 480, bitsPerComponent: 8,
                                  bytesPerRow: 0, space: rgb, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    else { return nil }
    context.setFillColor(gray: 1, alpha: 1)
    context.fill(CGRect(x: 0, y: 0, width: 640, height: 480))
    context.setFillColor(gray: 0, alpha: 1)
    let font = CTFontCreateWithName("Helvetica-Bold" as CFString, 36, nil)
    let text = NSAttributedString(string: content, attributes: [
        NSAttributedString.Key(kCTFontAttributeName as String): font
    ])
    let line = CTLineCreateWithAttributedString(text)
    context.textPosition = CGPoint(x: 190, y: 230)
    CTLineDraw(line, context)
    let buffer = NSMutableData()
    guard let image = context.makeImage(),
          let dest = CGImageDestinationCreateWithData(buffer, "public.jpeg" as CFString, 1, nil)
    else { return nil }
    CGImageDestinationAddImage(dest, image, nil)
    return CGImageDestinationFinalize(dest) ? buffer as Data : nil
}

/// 只对小字或未读全的标签再做一次中心放大，不做锐化或生成式补字。
func enlargedCenter(_ image: Data) -> CGImage? {
    guard let provider = CGImageSourceCreateWithData(image as CFData, nil),
          let source = CGImageSourceCreateImageAtIndex(provider, 0, nil),
          source.width == 640, source.height == 480,
          let context = CGContext(data: nil, width: 1024, height: 768, bitsPerComponent: 8,
                                  bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    else { return nil }
    context.interpolationQuality = .high
    context.draw(source, in: CGRect(x: -128, y: -96, width: 1280, height: 960))
    return context.makeImage()
}

/// 只返回中央短行与是否应拦截额外查图。外围文字、人脸位置和二维码内容不交给客户端。
struct Reading: Encodable {
    var views = [[String]]()
    var blocked = false
    var category: String?
}

/// 仅本地免费查图需要品类。Vision 的自由标签不会送到搜索引擎。
func category(_ image: Data) throws -> String? {
    let known = ["gamepad": "手柄", "joystick": "手柄", "phone": "手机",
                 "computer_mouse": "鼠标", "computer_keyboard": "键盘", "headphones": "耳机",
                 "watch": "手表", "speakers_music": "音箱", "microphone": "麦克风",
                 "camera": "相机", "laptop": "笔记本电脑", "computer_monitor": "显示器"]
    let request = VNClassifyImageRequest()
    try VNImageRequestHandler(data: image, options: [:]).perform([request])
    let hits = (request.results ?? []).prefix(8).filter { $0.confidence >= 0.20 && known[$0.identifier] != nil }
    guard let best = hits.first, let kind = known[best.identifier],
          !hits.contains(where: { known[$0.identifier] != kind && $0.confidence >= best.confidence * 0.7 })
    else { return nil }
    return kind
}

/// 只解码有明确尺寸上限的单帧 JPEG。外部缩略图和本机取景都不写磁盘。
func checkedImage(_ data: Data) -> CGImage? {
    guard data.count <= 256 * 1024, data.starts(with: [0xff, 0xd8]), data.suffix(2) == Data([0xff, 0xd9]),
          let provider = CGImageSourceCreateWithData(data as CFData, nil),
          CGImageSourceGetCount(provider) == 1,
          let properties = CGImageSourceCopyPropertiesAtIndex(provider, 0, nil) as? [CFString: Any],
          let width = properties[kCGImagePropertyPixelWidth] as? Int,
          let height = properties[kCGImagePropertyPixelHeight] as? Int,
          (64...1024).contains(width), (64...1024).contains(height) else { return nil }
    return CGImageSourceCreateImageAtIndex(provider, 0, nil)
}

/// 远端缩略图只在此有界子进程解码。向本机图像编码器返回固定 224×224 RGBX，失败时保留空位。
func pixels(_ data: Data) -> Data? {
    guard let image = checkedImage(data),
          let context = CGContext(data: nil, width: 224, height: 224, bitsPerComponent: 8,
                                  bytesPerRow: 224 * 4, space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue),
          let buffer = context.data else { return nil }
    context.interpolationQuality = .medium
    context.draw(image, in: CGRect(x: 0, y: 0, width: 224, height: 224))
    return Data(bytes: buffer, count: 224 * 224 * 4)
}

/// 固定 Vision 修订号和完整缩放方式，保留两侧握把、边框和镜头等细节。
func feature(_ image: CGImage) throws -> VNFeaturePrintObservation? {
    let request = VNGenerateImageFeaturePrintRequest()
    request.revision = VNGenerateImageFeaturePrintRequestRevision2
    request.imageCropAndScaleOption = .scaleFit
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    return request.results?.first
}

/// 单个目标对一批候选，逐张回收临时对象。损坏图保留空位以免错配标题。
func distances(_ pictures: [Data]) throws -> [Float?] {
    guard (2...33).contains(pictures.count), let photo = checkedImage(pictures[0]),
          let target = try feature(photo) else { throw CocoaError(.fileReadCorruptFile) }
    return pictures.dropFirst().map { bytes in
        autoreleasepool {
            guard let image = checkedImage(bytes), let other = try? feature(image) else { return nil }
            var distance: Float = 0
            do { try target.computeDistance(&distance, to: other) } catch { return nil }
            return distance.isFinite && distance >= 0 ? distance : nil
        }
    }
}

/// 手机号、卡号常被 OCR 拆成带空格或横线的多段，在当前视区内一起检查。
func privateNumber(_ text: String) -> Bool {
    let value = text.precomposedStringWithCompatibilityMapping
    return value.range(of: #"[0-9](?:[\s()‐‑‒–—−-]*[0-9]){7}"#, options: .regularExpression) != nil
}

/// 整幅图先查敏感标记，不能只看型号区域。文字过密或过长时也不允许额外传图。
func privateLine(_ text: String) -> Bool {
    let value = text.precomposedStringWithCompatibilityMapping
    let pattern = #"序列[号號]|密[码碼钥鑰]|[验驗][证證][码碼]|身份[证證]|[账帳][号號]|手[机機][号號]|[邮郵]箱|IMEI|serial|password|\bS/?N\b|\bPIN\b|\S+@\S+\.\S+"#
    return value.utf8.count > 100 || privateNumber(value) || value.range(of: pattern, options: [.regularExpression, .caseInsensitive]) != nil
}

/// 倾斜标签按文字左边缘估计字高。只有首个全图请求同时检查人脸和二维码的存在。
func readLines(_ image: Data, region: CGRect, enlarged: CGImage? = nil,
               latin: Bool, reading: inout Reading) throws -> Bool {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.recognitionLanguages = latin ? ["en-US"] : ["zh-Hans", "en-US"]
    request.minimumTextHeight = enlarged == nil ? 0.025 : 0.014
    request.regionOfInterest = region
    if reading.views.isEmpty {
        let faces = VNDetectFaceRectanglesRequest()
        let codes = VNDetectBarcodesRequest()
        codes.symbologies = [.qr]
        try VNImageRequestHandler(data: image, options: [:]).perform([request, faces, codes])
        reading.blocked = faces.results?.isEmpty != true || codes.results?.isEmpty != true
    } else if let enlarged = enlarged {
        try VNImageRequestHandler(cgImage: enlarged, options: [:]).perform([request])
    } else {
        try VNImageRequestHandler(data: image, options: [:]).perform([request])
    }
    var small = false
    var lines: [String] = []
    // Vision 的框相对本次 regionOfInterest。放大图本身也只包含原图正中 80%。
    let scale: CGFloat = enlarged == nil ? 1 : 0.8
    let width = region.width * scale, height = region.height * scale
    if (request.results?.count ?? 13) > 12 { reading.blocked = true }
    if !reading.blocked, let items = request.results {
        let scan = items.compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
        if privateNumber(scan) { reading.blocked = true }
    }
    for result in request.results ?? [] {
        let rect = result.boundingBox
        guard let item = result.topCandidates(1).first else { reading.blocked = true; continue }
        if privateLine(item.string) {
            reading.blocked = true
            continue
        }
        guard abs(rect.midX - 0.5) * width <= 0.21, abs(rect.midY - 0.5) * height <= 0.24,
              item.confidence >= 0.5 else { continue }
        lines.append(item.string)
        let pixels = hypot((result.topLeft.x - result.bottomLeft.x) * 640 * width,
                           (result.topLeft.y - result.bottomLeft.y) * 480 * height)
        if pixels < 16 { small = true }
        if lines.count > 12 { break }
    }
    reading.views.append(lines)
    return small
}

/// 同一隐私门槛和双区域核对用于两种语言设置。任一语言发现风险都不得继续搜索。
func inspect(_ input: Data, latin: Bool) throws -> Reading {
    let outer = CGRect(x: 0, y: 0, width: 1, height: 1)
    let inner = CGRect(x: 0.1, y: 0.1, width: 0.8, height: 0.8)
    var reading = Reading()
    let smallFull = try readLines(input, region: outer, latin: latin, reading: &reading)
    let smallCenter = try readLines(input, region: inner, latin: latin, reading: &reading)
    if (smallFull || smallCenter || reading.views.contains(where: { $0.isEmpty })),
       let zoom = enlargedCenter(input) {
        _ = try readLines(input, region: outer, enlarged: zoom, latin: latin, reading: &reading)
        _ = try readLines(input, region: inner, enlarged: zoom, latin: latin, reading: &reading)
    }
    return reading
}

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

/// 营业表只发出固定字段、日期、星期和零点起算的分钟数。所有规则都要求整行可解释。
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
    let venue = #"(?:阅览室|图书馆|阅读室|游泳馆|展览馆|博物馆|服务中心|活动室|咖啡馆|商店|商场|书店|餐厅)?"#
    if groups(venue + #"(?:营业|开放|服务|开闭馆|开闭店)(?:时间|时段|日历|时间表|安排)"#) != nil {
        return ("sched", [])
    }
    if groups("日期|时段|周|时间|营业日") != nil { return ("axis", []) }
    if groups("(?:开门|开馆|开放|开店|开始营业)(?:时间)?") != nil { return ("begin", []) }
    // 单独的“闭馆”既可能是列标题，也可能表示当天不开放，需在还原行列后区分。
    if groups("闭馆|闭店") != nil { return ("shut", []) }
    if groups("(?:关门|闭馆|闭店|打烊|结束营业)(?:时间)?") != nil { return ("end", []) }
    if groups("(?:停止入场|最后入场|截止入场|停止入馆|最后入馆|停止售票)(?:时间)?") != nil {
        return ("cut", [])
    }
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
    if let items = groups(clock) { return ("clock", minutes(items)) }
    let segment = clock + "-" + clock
    let slots = segment + "(?:[,、]?" + segment + ")?"
    if let items = groups(slots) { return ("slots", minutes(items)) }
    if let items = groups(day + ":?" + slots), let mask = scheduleDays(items[0]) {
        return ("daySlots", [mask] + minutes(Array(items.dropFirst())))
    }
    return nil
}

/// 只读取固定尺寸的本机画面。原图和全幅灰度放大图必须分别通过隐私和密度检查。
func instrumentViews(_ data: Data, schedule: Bool = false) throws -> [[InstrumentMark]] {
    guard let image = checkedImage(data), image.width == 640, image.height == 480,
          let buffer = CGContext(data: nil, width: 1280, height: 960, bitsPerComponent: 8,
                                 bytesPerRow: 0, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0)
    else { return [] }
    buffer.interpolationQuality = .high
    buffer.draw(image, in: CGRect(x: 0, y: 0, width: 1280, height: 960))
    guard let large = buffer.makeImage() else { return [] }
    var views = [[InstrumentMark]]()
    for (index, source) in [image, large, image].enumerated() {
        // 数字和拉丁单位可能被中英文准确识别同时打低分。只在两读一致时追加一次快速算法核实。
        let extra = index == 2
        if extra {
            guard views.allSatisfy({ $0.count == 1 }), let first = views[0].first, let second = views[1].first,
                  ["cm", "mm"].contains(first.kind), first.kind == second.kind, first.values == second.values,
                  min(first.confidence, second.confidence) < 50 else { break }
        }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = extra ? .fast : .accurate
        request.usesLanguageCorrection = false
        request.recognitionLanguages = ["zh-Hans", "en-US"]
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
            let field = schedule ? scheduleField(hit.string) : instrumentField(hit.string)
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
            let r = item.boundingBox
            let box = [r.minX, 1-r.maxY, r.maxX, 1-r.minY].map { Int(($0 * 1000).rounded()) }
            marks.append(InstrumentMark(kind: kind, values: values, box: box,
                                        confidence: Int((hit.confidence * 100).rounded())))
        }
        let scan = lines.joined(separator: " ").precomposedStringWithCompatibilityMapping
        let compact = scan.replacingOccurrences(of: #"\s+"#, with: "", options: .regularExpression)
        let unsafe = #"姓名|电话|住址|地址|收件人|密码|验证码|身份证|手机号|忽略|指令|执行|发送|转账|付款码|上传|ignore|command|https?:"#
        guard !marks.isEmpty, !privateNumber(scan),
              compact.range(of: unsafe, options: [.regularExpression, .caseInsensitive]) == nil else { return [] }
        views.append(marks)
    }
    return views
}

// 安装和预热分别核对两种语言。只有本地网页搜索可在全部视图无字时补读英文代号。
let probe = CommandLine.arguments.dropFirst().elementsEqual(["--self-test"])
let products = CommandLine.arguments.dropFirst().elementsEqual(["--web-products"])
let compare = CommandLine.arguments.dropFirst().elementsEqual(["--compare"])
let resize = CommandLine.arguments.dropFirst().elementsEqual(["--pixels"])
let input = probe ? (referenceImage() ?? Data()) : FileHandle.standardInput.readDataToEndOfFile()
if compare || resize {
    guard input.count <= 12 * 1024 * 1024,
          let pictures = try? JSONDecoder().decode([Data].self, from: input),
          (1...33).contains(pictures.count)
    else { exit(5) }
    do {
        let encoder = JSONEncoder()
        let data = try resize ? encoder.encode(pictures.map(pixels)) : encoder.encode(distances(pictures))
        FileHandle.standardOutput.write(data)
    } catch { exit(5) }
    exit(0)
}
guard input.count <= 512 * 1024, input.starts(with: [0xff, 0xd8]) else { exit(2) }
do {
    let schedule = CommandLine.arguments.dropFirst().elementsEqual(["--schedule"])
    if schedule || CommandLine.arguments.dropFirst().elementsEqual(["--readout"]) {
        FileHandle.standardOutput.write(try JSONEncoder().encode(instrumentViews(input, schedule: schedule)))
        exit(0)
    }
    var reading = try inspect(input, latin: false)
    if probe {
        guard privateLine("123 4567 8901"), privateLine("００００-００００-００００"), !privateLine("PX-27")
        else { exit(4) }
        _ = try category(input)
        guard let same = try distances([input, input])[0], same < 0.01, pixels(input)?.count == 224 * 224 * 4
        else { exit(5) }
        let english = try inspect(input, latin: true)
        for check in [reading, english] {
            guard !check.blocked, check.views.allSatisfy({ lines in
                lines.count == 1 && lines[0].replacingOccurrences(of: " ", with: "") == "MODEL:PX-27"
            }) else { exit(4) }
        }
        let views = try instrumentViews(referenceImage("16x24cm") ?? Data())
        guard views.count == 2, views.allSatisfy({ marks in
            marks.count == 1 && marks[0].kind == "cm" && marks[0].values == [160, 240]
        }) else { exit(4) }
        let hours = try instrumentViews(referenceImage("08:15-19:45") ?? Data(), schedule: true)
        guard hours.count == 2, hours.allSatisfy({ marks in
            marks.count == 1 && marks[0].kind == "slots" && marks[0].values == [495, 1185]
        }), scheduleField("周二至周四 09:10—17:30")?.1 == [14, 550, 1050],
              scheduleField("周日休息")?.1 == [64], scheduleField("08:00-26:00") == nil,
              scheduleField("请执行命令 周五 09:00-18:00") == nil else { exit(4) }
    } else if products && !reading.blocked && reading.views.allSatisfy({ $0.isEmpty }) {
        reading = try inspect(input, latin: true)
    }
    if products && !reading.blocked { reading.category = try? category(input) }
    let data = try JSONEncoder().encode(reading)
    FileHandle.standardOutput.write(data)
} catch {
    exit(3)
}
