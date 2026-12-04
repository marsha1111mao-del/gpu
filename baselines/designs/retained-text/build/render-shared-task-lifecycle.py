from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


root = Path(__file__).resolve().parents[1]
fonts = root / "build/gpu-security-ppt-20261104/tool-root/usr/share/fonts/opentype/noto"
extra = 5 * 176
canvas = Image.new("RGB", (1460, 1950 + extra), "#f5f7fa")
draw = ImageDraw.Draw(canvas)
ink, subtle, rule = "#142539", "#42556a", "#d9e2ec"
blue, violet = "#15548b", "#693a8e"


def put(x, y, value, px=25, color=ink, bold=False, max_x=1400):
    face = "Bold" if bold else "Regular"
    font = ImageFont.truetype(str(fonts / f"NotoSansCJK-{face}.ttc"), px, index=2)
    assert x + draw.textlength(value, font=font) <= max_x, value
    draw.text((x, y), value, font=font, fill=color, anchor="lt")


put(62, 50, "GPU 共享逐接口执行流程", 48, bold=True)
put(62, 117, "RK3588 / Mali-G610  ·  GPUVM、BO、映射、队列、提交与回收", 24, subtle)
draw.rectangle((62, 166, 1398, 245), fill="#eaf0f6")
put(83, 183, "应用初始化", 23, bold=True)
put(275, 183, "open DRM 节点 → OPEN_SESSION → 查询设备能力", 24)
put(275, 216, "按对象依赖展示。BO 的分配、映射与组创建可交错。", 21, subtle)
put(87, 269, "接口与阶段", 21, subtle, True)
put(345, 269, "执行方与状态转移", 21, subtle, True)
put(960, 269, "计时位置及观测值", 21, subtle, True)

stages = [
    ("创建地址空间", "VM_CREATE", "#236785",
     ["Client → RMM 创建可信 context",
      "Client → Proxy 发 VM_IMPORT，登记 VM ID",
      "设置 VA 分界 → 返回可用 GPUVM"],
     [("单 Client RPC 分量", violet),
      ("VM_IMPORT 69.611 µs／次", violet),
      ("上下文创建与 VA 设置另计", subtle)]),
    ("分配缓冲区", "BO_CREATE", "#236785",
     ["Client 分配私有 BO、设置后备页属性",
      "经 BO_IMPORT 在 Proxy 登记元数据",
      "返回 BO handle，后续再把 BO 绑定到 GPUVA"],
     [("单 Client RPC 分量", violet),
      ("BO_IMPORT 105.960 µs／次", violet),
      ("BO 分配与可信登记另计", subtle)]),
    ("CPU 映射", "BO_MMAP_OFFSET", "#236785",
     ["Client 先返回文件 offset",
      "用户态以该 offset 调用 mmap()",
      "Client 建 CPU VMA，按需填入权重或命令"],
     [("三 Client 未单独记录 ioctl 墙钟", subtle),
      ("应用 CPU 地址与 GPUVA 分属不同空间", subtle)]),
    ("绑定 GPU 地址", "VM_BIND", "#236785",
     ["Client 映射 worker 等依赖",
      "RMM MAP_BEGIN / MAP_STEP → 提交页表版本",
      "交付 bind fence → VM_SYNC 对齐 Proxy 镜像"],
     [("单 Client RPC 分量", violet),
      ("VM_SYNC 56.638 µs／次", violet),
      ("页表事务与 worker 等候另计", subtle)]),
    ("建立队列组", "GROUP_CREATE", "#236785",
     ["Client 校验 VM ID 和队列配置",
      "RMM 建 group 和受保护队列",
      "Proxy 登记 group → 返回 Client group handle"],
     [("单 Client RPC 分量", violet),
      ("GROUP_CREATE 109.007 µs／次", violet),
      ("三 Client 创建成功标记间隔见正文", blue)]),
    ("提交并接纳", "GROUP_SUBMIT", "#236785",
     ["Client 建 job、输入依赖和输出 fence",
      "ioctl 返回后，worker 仍可能等依赖",
      "依赖就绪 → 同步映射 → RMM 接纳并发 token"],
     [("三 Client：ioctl 入队未独立测量", subtle),
      ("单 Client Client staging 17.826 µs／次", violet)]),
    ("发布与启动", "Publish", "#2462a1",
     ["Client → RMM：优先直接派发",
      "直接派发未命中 → Proxy 租约 RPC → RMM",
      "切换槽位、缓存交接、发布 ring、启动设备"],
     [("三 Client ResNet50／worker 调用", blue),
      ("派发 1.464–1.876 ms", blue),
      ("发布续作 0.524–0.726 ms", blue)]),
    ("执行与观察", "Execute", "#187766",
     ["GPU 取命令 → 计算或绘制 → 产生完成依据",
      "Client 可借助 Proxy 等待进展提示",
      "pending 时保留任务并重新观察"],
     [("纯 GPU 排队、执行均缺独立打点", subtle),
      ("三 Client GEMM128 应用观察", blue),
      ("glFinish() 1.411 ms／输出，跨阶段", blue)]),
    ("完成与结果交付", "Complete", "#286aa3",
     ["RMM FINISH：核实完成、错误与可见性",
      "Client 交付 fence → 应用继续",
      "应用按 API 读回结果并做数值校验"],
     [("ResNet50 完成阶段 0.498–0.603 ms／调用", blue),
      ("GEMM128 读回 3.729 ms／输出", blue),
      ("GEMM128 校验 0.753 ms／输出", blue)]),
    ("撤映射与销毁", "UNMAP / DESTROY", "#556579",
     ["UNMAP 提交新的页表版本",
      "GROUP_DESTROY、关闭 BO、VM_DESTROY",
      "任务与对象各自在引用释放条件满足后回收"],
     [("单 Client RPC 分量（µs／次）", violet),
      ("Group 98.642，BO 53.172，VM 92.555", violet),
      ("三 Client 完整撤权未独立测量", subtle)]),
]

assert extra == (len(stages) - 5) * 176
for index, (title, paper, color, flow, timing) in enumerate(stages):
    y = 307 + index * 176
    draw.rounded_rectangle((62, y, 1398, y + 151), radius=10, fill="white", outline=rule, width=2)
    draw.rounded_rectangle((62, y, 72, y + 151), radius=4, fill=color)
    put(90, y + 29, title, 29, color, True, 322)
    put(90, y + 77, paper, 22, subtle, max_x=322)
    draw.line((323, y + 20, 323, y + 130), fill=rule, width=2)
    draw.line((936, y + 20, 936, y + 130), fill=rule, width=2)
    for j, line in enumerate(flow):
        put(345, y + 29 + j * 35, line, 24, ink, j == 0, 919)
    for j, (line, text_color) in enumerate(timing):
        put(960, y + 29 + j * 35, line, 21, text_color, j == 0, 1380)
    if index + 1 < len(stages):
        x, a = 187, y + 151
        draw.line((x, a + 2, x, a + 17), fill=color, width=3)
        draw.polygon(((x - 6, a + 16), (x + 6, a + 16), (x, a + 24)), fill=color)

put(62, 1201 + extra, "两项三 Client 实测的时间分布", 32, bold=True)
put(62, 1245 + extra, "两条横栏各用自己的时间尺度。上方各阶段框等高。", 22, subtle)


def strip(y, title, subtitle, parts):
    put(62, y, title, 26, bold=True)
    put(62, y + 42, subtitle, 22, subtle)
    x, right, top = 62, 1398, y + 81
    draw.rectangle((x, top, right, top + 28), fill="#e0e7ef")
    total = sum(width for width, _, _ in parts)
    cumulative = 0
    for width, _, color in parts:
        start = x + round((right - x) * cumulative / total)
        cumulative += width
        end = x + round((right - x) * cumulative / total)
        draw.rectangle((start, top, end - 1, top + 28), fill=color)
    for idx, (_, text, color) in enumerate(parts):
        col, row = idx % 2, idx // 2
        left, baseline = x + 675 * col, top + 48 + 37 * row
        draw.rectangle((left, baseline + 6, left + 16, baseline + 22), fill=color)
        put(left + 27, baseline, text, 23, max_x=left + 640)


strip(1293 + extra, "ResNet50 整批 253.171 s",
      "每端 20 次正式推理，Host 从首次提交计到最后应用结束标记",
      [(166.397488264, "准备与预热屏障 166.397 s（65.73%）", "#236785"),
       (85.990560943, "放行到最后正式计时结束 85.991 s", "#207f6a"),
       (0.782515379, "结果汇总和应用清理尾部 0.783 s", "#b66a18")])
strip(1505 + extra, "GEMM128 已测四段 6.307 ms／输出",
      "三 Client 等权平均，每端 30 个正式输出，覆盖相邻应用计时段",
      [(0.413509, "GL API 提交 0.414 ms", "#2462a1"),
       (1.411200, "glFinish() 等待 1.411 ms", "#207f6a"),
       (3.729438, "glReadPixels() 读回 3.729 ms", "#b66a18"),
       (0.753310, "CPU 校验 0.753 ms", "#556579")])

draw.line((62, 1733 + extra, 1398, 1733 + extra), fill=rule, width=2)
put(62, 1762 + extra, "计时边界", 24, bold=True)
put(222, 1762 + extra, "单 Client RPC 只覆盖对应消息的往返，逐接口完整墙钟须独立测量。", 22, subtle)
put(222, 1799 + extra, "三 Client worker 统计覆盖加载、预热和正式推理，包含重试。", 22, subtle)
put(222, 1836 + extra, "任务部分沿论文事务顺序展开，接纳与准备合并展示。", 22, subtle)
put(222, 1873 + extra, "完整运行号、源码位置与精确计时终点见报告。", 22, subtle)

output = root / "docs/shared/figures/gpu-shared-task-lifecycle-3client.png"
output.parent.mkdir(parents=True, exist_ok=True)
canvas.save(output, optimize=True)
