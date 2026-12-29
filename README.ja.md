[English](README.md) · [中文](README.zh-CN.md) · **日本語**

# Meteor App

**一晩分の写真から流星を探し、仕上げた星空写真の上に、星の位置に合わせて正しく配置します。**

[![Meteor App 紹介動画、35 秒](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/trailer_ja.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/trailer/ja.html)

*紹介動画：35 秒、音声あり。クリックすると再生ページが開きます。* **[アプリを無料でダウンロード](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/latest)**

![1 枚の星空写真に配置した 262 個のふたご座流星](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/result.jpg)

*1 枚のパノラマに配置した 262 個のふたご座流星。複数のカメラで、複数の夜に撮影しました。どの流星も、元の写真で周囲に写っている星を使って配置しています。*

生成 AI は使いません。どの流星も、元の写真の RAW データから取り出したものです。処理はすべて自分のパソコンの中で行います。写真は読み込むだけで変更せず、インターネットには何も送信しません。

## ダウンロード

**[最新版をダウンロード](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/latest)**：無料、Python は不要です。表示言語：English、中文、日本語。

| パソコン | ファイル | 初めて起動するとき |
|---|---|---|
| Windows 10 または 11（64 ビット） | `Meteor-App-…-windows.zip` | ZIP 全体を展開し、`Meteor App.exe` をダブルクリックします。Windows の警告では「詳細情報」、「実行」の順に押します。 |
| Apple チップの Mac（M1 以降）、macOS 12.3 以降 | `Meteor-App-…-mac-apple-chip.zip` | ZIP を展開し、アプリを「アプリケーション」フォルダーに移してから開きます。macOS の警告では「完了」を押し、「システム設定」>「プライバシーとセキュリティ」で「このまま開く」を押します。macOS 12〜14 では、アプリを右クリックして「開く」を選びます。 |

有料のデジタル署名がないため、初回だけ警告が出ます。どの ZIP にも日本語の説明書 `はじめにお読みください.txt` が入っています。

### 流星の写真が手元にないときは

**[テスト用の写真をダウンロード](https://haoxinhuang.github.io/Meteor-Shower-App/test_photos/Meteor-App-test-photos.zip)**（18 MB）：小さな写真 24 枚（うち 5 枚に流星）と、流星を配置する星空写真 1 枚です。中の説明書に沿って、約 5 分ですべての手順を試せます。答えは最後にあります。

### バージョン 1.3.2 の新機能

- **長い流星を本当の端まで。** 流星の光を続くところまでたどり、暗い尾も残します。
- **合成パノラマ。** つなぎ目のそばの流星も、周囲の星で位置を確かめられれば配置します。
- **目視確認：** マウスホイールで拡大・縮小でき（写真全体まで）、画像をドラッグして動かせます。
- **2 台のカメラに写った同じ流星は、** 1 回だけ表示します。

以前のバージョンの結果もそのまま使えます。本来の長さにするには、手順 5 でもう一度測定と分類を行い、レイヤーを作り直してください。必要なときはアプリが知らせます。

## 動画

[![デモ動画、30 秒](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/demo.jpg)](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/meteor_app_demo_30s.mp4)

*デモ動画、30 秒、音声なし、文字は英語です。クリックするとダウンロードします（9 MB）。*

| 使い方（音声なし） | English | 中文 | 日本語 |
|---|---|---|---|
| **自分で操作する**、4 分 | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-guide-en.mp4) | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-guide-zh.mp4) | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-guide-ja.mp4) |
| **AI アシスタントに操作してもらう**、3 分 | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-AI-guide-en.mp4) | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-AI-guide-zh.mp4) | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-AI-guide-ja.mp4) |

各ファイルは 40〜69 MB です。1 本目のウィンドウはバージョン 1.0 のもので、今の見た目とは少し違います。1.3 以降の新機能は動画には出てきません。2 本目の最後に少し出てくる Sky Solver は別のプログラムで、このページにはありません。

## できること

```text
夜空の写真のフォルダーを選ぶ（RAW でも JPEG でも、複数のカメラでも可）
        ▼
検索：1 枚の写真だけに写っている光の筋を探す
        ▼
候補を目で確認する：流星、流星ではない、不明
        ▼
写真の星から、各カメラのレンズの特性を求める
        ▼
RAW データから流星を切り出し、流星群ごとに分類する（35 の流星群）
        ▼
仕上げた写真の星を特定する（1 枚の写真、スタック、合成パノラマ）
        ▼
近くの星に合わせて流星を配置し、見ながら明るさ、色、グローを調整する
        ▼
16 ビット TIFF のレイヤーを 1 枚書き出す（黒または透明の背景、Photoshop などで使用）
```

仕上げた写真で流星の周囲に十分な星が見えないときは、その流星は配置しません。無理に置くことはありません。

### 手順を図で見る（クリックで拡大）

| | |
|---|---|
| [![流星を探す](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_1_find_ja.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_1_find_ja.jpg) | [![星を特定する](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_2_sky_ja.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_2_sky_ja.jpg) |
| [![流星群ごとに分類する](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_3_sort_ja.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_3_sort_ja.jpg) | [![星に合わせて配置する](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_4_place_ja.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_4_place_ja.jpg) |
| [![流星を強調する](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_5_enhance_ja.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_5_enhance_ja.jpg) | [![写真に合成する](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_6_merge_ja.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_6_merge_ja.jpg) |

[![流星の見た目をそろえる：左は明るさと色が撮影したまま、右はそろえた後](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/even_ja.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/even_ja.jpg)

*バージョン 1.3 から：すべてのカメラを同じホワイトバランスにできます。色温度と色かぶり補正は、全カメラまたは 1 台ずつ調整できます。暗い流星と明るい流星の明るさを、スライダー 1 つで近づけられます。*

![目視確認：人工衛星は 3 枚すべてに、流星は 1 枚だけに写る](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/app_review_ja.jpg)

*目視確認。上の線は 3 枚すべてに写っているので人工衛星、下の線は 1 枚だけに写っているので流星です。*

![写真に流星を配置するページ](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/app_meteors_ja.jpg)

*最後の手順。スライダーを動かすと、写真の表示も変わります。*

## 使える写真

- 三脚に固定して、同じ夜に続けて撮影した多数の写真。各写真を前後の写真と比べます。
- 一般的なメーカーの RAW ファイルと JPEG。Canon、Nikon、Olympus、Sony の実際の写真で確認しました。ほかのメーカーも同じライブラリー（LibRaw）で読み込みますが、実際の流星写真では試していません。
- 速度（Intel i7-14700F のパソコン 1 台で測定）：RAW 写真 11,035 枚の検索に 9 分。

## 分かっている制限

- 検索では、各 RAW ファイルに入っているプレビュー画像を読み込みます。大きなプレビューのないカメラでは、暗い流星が見つかりにくくなります。
- 人工衛星の暗い閃光は、暗い流星と区別できないことがあります。そのため目視確認が必要です。
- 合成パノラマは、つなぎ目で数ピクセルずれています。つなぎ目をまたぐ流星は、両側に同時に合わせることができません（テストでは最大 6.5 ピクセルのずれ）。
- 暗い尾は統計的な方法で見つけるため、同じ線上の星やノイズが尾として残ることがまれにあります。
- 同じホワイトバランスにするには RAW ファイルが必要です。JPEG の写真は元の色のままですが、色温度と色かぶり補正のスライダーは使えます。DNG ファイルは試していません。
- 試していないもの：赤道儀での追尾撮影、望遠レンズ、月明かりのある空、Mac での数千枚の処理。Mac 版は MacBook Air（M1、8 GB）1 台で確認しました（最後に確認したのは 1.2.3）。1.3.2 の Mac 用ファイルは、まだ Windows 上でしか確認していません。
- 中国語と日本語の文章は、母語話者の確認を受けていません。訂正を歓迎します。

## 問題の報告と提案

[Issues](https://github.com/HaoxinHuang/Meteor-Shower-App/issues) に、お使いのパソコンと行った操作を書いてください。メッセージが出て終了した場合は `error.txt` を添付してください（場所は `はじめにお読みください.txt` にあります）。写真は通常必要ありません。

パソコンでコマンドを実行できる AI アシスタントに、このアプリを使ってもらうこともできます。手順は ZIP の中の `AI_GUIDE.md` にあります。

ソースコード、数学的な方法、開発者向けの説明は[英語のページ](README.md#for-programmers)をご覧ください。

## ライセンス

[MIT ライセンス](LICENSE)：使用、変更、共有は自由です。作者の名前は残してください。恒星のリストには別のライセンス（CC BY-SA 4.0）があります。[CREDITS.md](CREDITS.md) をご覧ください。`pictures` の画像、テスト用の写真、紹介動画、デモ動画は実際の夜空の写真で、MIT ライセンスの対象外です。ほかで使う場合は、先にお問い合わせください。
