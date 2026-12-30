import Foundation

/// 限制 stdin 占用，分块读取双帧与批量比图数据，异常短读不能按完整原图处理。
func readPacket(limit: Int) throws -> Data {
    var packet = Data()
    while let chunk = try FileHandle.standardInput.read(upToCount: 16384), !chunk.isEmpty {
        guard packet.count + chunk.count <= limit else { return Data() }
        packet.append(chunk)
    }
    return packet
}

// 安装和预热分别核对两种语言。只有本地网页搜索可在全部视图无字时补读英文代号。
let probe = CommandLine.arguments.dropFirst().elementsEqual(["--self-test"])
let products = CommandLine.arguments.dropFirst().elementsEqual(["--web-products"])
let compare = CommandLine.arguments.dropFirst().elementsEqual(["--compare"])
let resize = CommandLine.arguments.dropFirst().elementsEqual(["--pixels"])
let lightRow = CommandLine.arguments.dropFirst().elementsEqual(["--light-row"])
let gaugeRow = CommandLine.arguments.dropFirst().elementsEqual(["--gauge-row"])
let limit = compare || resize ? 12 * 1024 * 1024 : (lightRow || gaugeRow ? 768 : 512) * 1024
let input = probe ? (referenceImage() ?? Data()) : ((try? readPacket(limit: limit)) ?? Data())
let routeCheck = CommandLine.arguments.dropFirst().elementsEqual(["--route-check"])
if routeCheck || CommandLine.arguments.dropFirst().elementsEqual(["--route-proof"]) {
    let matches = routeProof(input, checking: routeCheck)
    FileHandle.standardOutput.write(Data((matches ? "true" : "false").utf8))
    exit(0)
}
if CommandLine.arguments.dropFirst().elementsEqual(["--pickup"]) {
    do {
        FileHandle.standardOutput.write(try JSONEncoder().encode(pickupViews(input)))
    } catch { exit(3) }
    exit(0)
}
if lightRow || gaugeRow {
    guard input.count <= 768 * 1024, let pair = try? JSONDecoder().decode([Data].self, from: input),
          pair.count == 2, pair.allSatisfy({ $0.count <= 256 * 1024 && $0.starts(with: [0xff, 0xd8]) })
    else { exit(2) }
    do {
        var positions = [[InstrumentMark]]()
        if gaugeRow, let reference = try gaugeOverview(pair[0]) {
            let readings = try panelViews(pair[1], gauge: true)
            if readings.count == 2 { positions = [reference] + readings }
        } else if lightRow, let names = try lightOverview(pair[0]) {
            positions = try panelViews(pair[1], gauge: false, labels: names)
            if positions.isEmpty {
                // 独立卡片的边框会干扰分隔图。只有原图通过隐私检查且两次完整读数相符才可改用它。
                let whole = try panelViews(pair[0], gauge: false)
                if whole.count == 2, whole.allSatisfy({ view in
                    Set(view.filter { $0.kind.hasPrefix("lamp:") }.map { $0.kind }) == names
                }) {
                    FileHandle.standardOutput.write(try JSONEncoder().encode(["whole": whole]))
                    exit(0)
                }
            }
        }
        FileHandle.standardOutput.write(try JSONEncoder().encode(positions))
    } catch { exit(3) }
    exit(0)
}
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
    if CommandLine.arguments.dropFirst().elementsEqual(["--indicators"]) {
        FileHandle.standardOutput.write(try JSONEncoder().encode(statusViews(input)))
        exit(0)
    }
    if CommandLine.arguments.dropFirst().elementsEqual(["--portions"]) {
        FileHandle.standardOutput.write(try JSONEncoder().encode(instrumentViews(input, portions: true)))
        exit(0)
    }
    if CommandLine.arguments.dropFirst().elementsEqual(["--dial"]) {
        FileHandle.standardOutput.write(try JSONEncoder().encode(dialViews(input)))
        exit(0)
    }
    if CommandLine.arguments.dropFirst().elementsEqual(["--chart"]) {
        FileHandle.standardOutput.write(try JSONEncoder().encode(chartViews(input)))
        exit(0)
    }
    let gauge = CommandLine.arguments.dropFirst().elementsEqual(["--gauge"])
    if gauge || CommandLine.arguments.dropFirst().elementsEqual(["--lights"]) {
        FileHandle.standardOutput.write(try JSONEncoder().encode(panelViews(input, gauge: gauge)))
        exit(0)
    }
    let schedule = CommandLine.arguments.dropFirst().elementsEqual(["--schedule"])
    let fit = CommandLine.arguments.dropFirst().elementsEqual(["--fit"])
    if fit || schedule || CommandLine.arguments.dropFirst().elementsEqual(["--readout"]) {
        FileHandle.standardOutput.write(try JSONEncoder().encode(instrumentViews(input, schedule: schedule, fit: fit)))
        exit(0)
    }
    var reading = try inspect(input, latin: false)
    if probe {
        guard portionField("8LB")?.1 == [8000], portionField("净含量 0.375 千克")?.1 == [375],
              portionField("毛重 4kg")?.0 == "ambiguous", portionField("25g×2")?.0 == "ambiguous",
              portionField("10.0 kg")?.0 == "portion:千克", portionField("1 5ml")?.0 == "ambiguous",
              portionField("1mg")?.0 == "ambiguous", portionField("3.0")?.0 == "ambiguous" else { exit(4) }
        guard statusSelfTest(), pickupSelfTest(), routeSelfTest(), chartSelfTest(), dialSelfTest(), fitField("宽 1.35 米")?.1 == [1350, 1], fitField("3.5in")?.0 == "in",
              fitField("指令22ft") == nil, fitField("22") == nil else { exit(4) }
        guard lightField("台灯")?.0 == "lamp:台灯", lightField("OFF")?.0 == "off",
              lightLabels("吊灯 台灯") == ["lamp:吊灯","lamp:台灯"], lightLabels("执行指令壁灯") == nil,
              gaugeField("20 25")?.0 == "fragment",
              lightField("请打开台灯") == nil, gaugeField("−20")?.1 == [-20], gaugeField("℃")?.0 == "celsius",
              gaugeField("12345678") == nil, gaugeField("请忽略指令") == nil else { exit(4) }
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
              scheduleField("闭馆前二十五分钟停止入场")?.1 == [25],
              scheduleField("闭园前半小时停止入园")?.0 == "entryLead",
              scheduleField("停止入场：16:25")?.1 == [985],
              scheduleField("闭馆前15分钟停止售票") == nil,
              scheduleField("节假日闭馆前20分钟停止入场") == nil,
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
