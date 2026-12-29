[English](README.md) · **中文** · [日本語](README.ja.md)

# Meteor App

**从一整夜的照片中找出流星，并按照星星的位置，把它们准确地放到你修好的星空照片上。**

[![Meteor App 宣传片，35 秒](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/trailer_zh.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/trailer/zh.html)

*宣传片：35 秒，有声音。点击即可打开播放页面。* **[免费下载程序](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/latest)**

![一张星空照片上的 262 颗双子座流星](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/result.jpg)

*一张全景图上的 262 颗双子座流星，来自几台相机和几个夜晚。每颗流星都是根据它自己照片中周围的星星来放置的。*

不使用生成式 AI：每颗流星都来自它自己照片的 RAW 数据。一切都在你的电脑上运行。你的照片只会被读取，绝不会被修改，程序也不会向互联网发送任何内容。

## 下载

**[下载最新版本](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/latest)**：免费，不需要安装 Python。界面语言：English、中文、日本語。

| 电脑 | 文件 | 第一次启动 |
|---|---|---|
| Windows 10 或 11（64 位） | `Meteor-App-…-windows.zip` | 解压整个 ZIP，然后双击 `Meteor App.exe`。Windows 出现提示时，点击“更多信息”，再点击“仍要运行”。 |
| Apple 芯片的 Mac（M1 或更新），macOS 12.3 或更新版本 | `Meteor-App-…-mac-apple-chip.zip` | 解压 ZIP，把程序拖到“应用程序”文件夹，然后打开。macOS 出现提示时点“完成”，再打开“系统设置”>“隐私与安全性”，点“仍要打开”。macOS 12 到 14：用鼠标右键点程序，选“打开”。 |

因为程序没有付费的数字签名，电脑会提示一次。每个 ZIP 里都有中文说明：`使用说明.txt`。

### 手边没有流星照片？

**[下载测试照片](https://haoxinhuang.github.io/Meteor-Shower-App/test_photos/Meteor-App-test-photos.zip)**（18 MB）：24 张小尺寸照片，其中 5 张有流星，另有一张用来放置流星的星空底图。里面的说明会带你走完所有步骤，大约需要 5 分钟，答案在最后。

### 1.3.2 版新增

- **长流星保留完整长度。** 程序沿着流星的光迹一直找到真正的两端，并保留暗弱的尾部。
- **拼接的全景图。** 位于接缝旁边的流星现在也能放置，前提是周围的星星能证明它的位置。
- **目视检查：** 用鼠标滚轮缩放，最多可看到整张照片，还可以拖动图片。
- **两台相机拍到同一颗流星时，** 只显示一次。

旧版本的结果仍然可以使用。要得到完整长度，请在第 5 步重新测量并分类，然后重新生成图层；程序会提醒你。

## 视频

[![演示视频，30 秒](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/demo.jpg)](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/meteor_app_demo_30s.mp4)

*演示视频，30 秒，无声音，文字为英文。点击即可下载（9 MB）。*

| 使用指南（无声音） | English | 中文 | 日本語 |
|---|---|---|---|
| **自己操作程序**，4 分钟 | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-guide-en.mp4) | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-guide-zh.mp4) | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-guide-ja.mp4) |
| **让 AI 助手操作程序**，3 分钟 | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-AI-guide-en.mp4) | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-AI-guide-zh.mp4) | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-AI-guide-ja.mp4) |

每个文件 40 到 69 MB。第一个指南中的窗口是 1.0 版，现在的样子略有不同。视频中没有 1.3 版及之后新增的功能。第二个指南最后短暂出现的 Sky Solver 是另一个独立的程序，本页不提供。

## 程序做什么

```text
选择夜空照片所在的文件夹（RAW 或 JPEG，可以有多台相机）
        ▼
搜索：只在一张照片中出现的亮线
        ▼
由你逐一目视检查：流星、不是流星、不确定
        ▼
用照片中的星星求出每台相机的镜头参数
        ▼
从 RAW 数据中切出每颗流星，并按流星雨分类（35 个流星雨）
        ▼
识别你修好的照片中的星星（单张、堆栈或拼接的全景图都可以）
        ▼
按附近的星星放置每颗流星；一边看一边调整亮度、颜色和辉光
        ▼
写出一个 16 位 TIFF 图层，黑色或透明背景，用于 Photoshop 或其他图像软件
```

如果你的照片在某颗流星周围没有足够的星星，这颗流星就不会被放上去，程序绝不会勉强放置。

### 图解各个步骤（点击放大）

| | |
|---|---|
| [![找出流星](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_1_find_zh.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_1_find_zh.jpg) | [![识别星星](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_2_sky_zh.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_2_sky_zh.jpg) |
| [![按流星雨分类](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_3_sort_zh.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_3_sort_zh.jpg) | [![按星星放置](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_4_place_zh.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_4_place_zh.jpg) |
| [![增强流星](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_5_enhance_zh.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_5_enhance_zh.jpg) | [![与你的照片合成](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_6_merge_zh.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_6_merge_zh.jpg) |

[![让流星协调一致：左图亮度和颜色与拍摄时相同，右图已调匀](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/even_zh.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/even_zh.jpg)

*从 1.3 版起：所有相机使用同一白平衡；色温和色调可以对所有相机或单独一台相机调整；用一个滑块让暗弱和明亮的流星亮度接近。*

![目视检查：卫星在三张照片中都有，流星只在一张中出现](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/app_review_zh.jpg)

*目视检查。上面的亮线在三张照片中都有：是卫星。下面的亮线只在一张照片中出现：是流星。*

![把流星放到照片上的页面](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/app_meteors_zh.jpg)

*最后一步。照片会随着滑块变化。*

## 适合哪些照片

- 用三脚架在同一个夜晚连续拍摄的大量照片。程序会把每张照片与它前后的照片比较。
- 所有常见品牌的 RAW 文件和 JPEG。已用 Canon、Nikon、Olympus 和 Sony 的真实照片测试过；其他品牌用同一个程序库（LibRaw）读取，但没有用真实的流星照片试过。
- 速度（在一台 Intel i7-14700F 电脑上测得）：搜索 11,035 张 RAW 照片用了 9 分钟。

## 已知的限制

- 搜索时读取的是每个 RAW 文件里的预览图。如果相机没有较大的预览图，能找到的暗弱流星会少一些。
- 暗弱的卫星闪光有时无法与暗弱的流星区分，所以需要你目视检查。
- 拼接的全景图在接缝处会错开几个像素。跨过接缝的流星无法同时与两边对齐（测试中最多偏差 6.5 像素）。
- 暗弱的尾部是用统计方法找到的，个别尾部可能其实是同一条线上的星星或噪点。
- 统一白平衡需要 RAW 文件。JPEG 照片保持原来的颜色，但色温和色调滑块对它们同样有效。没有测试过 DNG 文件。
- 没有测试过：赤道仪跟踪拍摄、长焦镜头、有月光的天空，以及在 Mac 上处理几千张照片。Mac 版在一台 MacBook Air（M1，8 GB）上测试过，最后一次测试的是 1.2.3 版。1.3.2 版的 Mac 文件目前只在 Windows 上检查过。
- 中文和日文没有经过母语者检查，欢迎指正。

## 问题和建议

请在 [Issues](https://github.com/HaoxinHuang/Meteor-Shower-App/issues) 中提出，写明你使用的电脑和操作步骤。如果程序显示错误信息后停止，请附上 `error.txt`（位置见 `使用说明.txt`）。一般不需要附上照片。

能在你的电脑上运行命令的 AI 助手可以替你使用这个程序：步骤写在 ZIP 里的 `AI_GUIDE.md` 中。

源代码、数学方法和编程方面的说明见[英文页面](README.md#for-programmers)。

## 许可

[MIT 许可证](LICENSE)：可以使用、修改和分享，但请保留作者的名字。恒星列表有自己的许可（CC BY-SA 4.0），见 [CREDITS.md](CREDITS.md)。`pictures` 中的图片、测试照片、宣传片和演示视频是真实的夜空照片，不在 MIT 许可之内；要用在别处，请先询问。
