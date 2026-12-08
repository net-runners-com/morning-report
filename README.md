# morning-report

日本のSNS/検索トレンドを集めて1枚の朝イチレポートにする、標準ライブラリのみの軽量スクリプト。

```bash
python3 report.py           # テキストで表示
python3 report.py -n 10     # ソースごとの件数を増やす
python3 report.py --json    # 生データ
```

## ソース（すべて無キー・公開API/フィード）

- Google Trends（急上昇の公式RSS）
- Wikipedia日本語版の閲覧数ランキング
- Googleニュースのトップ
- Hacker News フロントページ
- Bluesky のトレンドトピック
- Mastodon のトレンドタグ（mastodon.social）
- はてなブックマークのホットエントリ
- X（旧Twitter）のトレンド — `trends24.in` のHTMLをパースして取得（公式の無料APIが無いため。サイト側のレイアウトが変わると `x` だけ失敗する）

検索エンジンの結果ページはスクレイピングしない。

## claude --cloud で動かす

GitHub に push した状態なら、Mac を閉じても Anthropic のクラウドVM上で実行できる。

```bash
claude --cloud "report.py を実行して、見出しの中から今日知っておくべき3件を選んで短く説明して"
```

クラウドVMには標準ライブラリしか無いので `report.py` はそのまま動く（websearch 本体の `osint`/`trends` アドオンのような外部ツール依存は無い）。

## 既知の制約

- `x`（trends24.in）はHTMLの構造依存。壊れたら他のソースは影響しない。
- クロスソース検出（`複数ソースで出ている話題`）は部分文字列一致なので、一般的すぎる語（地名・業種名など）で誤マッチすることがある。
- Wikipedia の集計には2〜6日のラグがある。
