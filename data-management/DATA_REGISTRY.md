# レース探偵 データ管理正本 / 2026-12-07
この文書は今後の開発に優先するデータ再利用契約。元データ・補完・加工・モデル・検証成果を分離する。
永続保存先は `archive/race-data` ブランチの `data-archive/`。GitHub Actions の期限付き artifact は正本としない。
本番 main、D1、公開済み買い目、モデルの変更は禁止（別途明示承認時のみ）。

## 既存データの正本と取得禁止範囲
| ID | 区分 | 正本・参照先 | 範囲と再取得禁止 |
|---|---|---|---|
| RAW-CALENDAR | 元データ | src/v1/ten-year-history-data/bin-00..08.ts | 2016-08-10〜2026-08-09のカレンダー34,566件、旧予想14,410レース。取得済み行の再収集禁止。 |
| RAW-RUNNERS | 元データ | data/ten-year-runners/YYYY-MM.json.gz | 歴史出走馬、15項目。取得済みの行・月の再収集禁止。 |
| RAW-LATE | 元データ | artifact 15979818712: late.json.gz | 2026-08〜12-06のD1スナップショット、レースメタ・出走馬・6券種払戻。日次差分のみ更新。 |
| RECOVERY | 補完データ | artifact 15987801837: recovered-cash/official-*.jsonl, recovery-base/targets-*.json | 公式照合済み補完データと承認済み欠損79件。補完済みデータの再収集禁止。 |
| CASH-CANON | 統合元データ | artifact 16027356664: cash-sources.json.gz, official-urls.json, cash-conflicts.json, data-completeness-gate.json | 35,682実開催、35,603全6券種揃い。出走馬493,719件。勝ち組合せ整合済み。ただし個々の払戻金額を全件独立照合したという意味ではない。 |
| FEATURES-72 | 加工データ定義 | scripts/research-all-races-72-discovery.py, scripts/research-class-weight-full-period.py | 56基礎項目+16相手関係。元データから再計算可能。保存済み計算結果を優先。 |
| FEATURES-55 | 加工データ定義 | scripts/research-mechanism-informed-cash.py | 55競馬機構に着目した項目。未観測はNaN、因果同定済みではない。 |
| PRODUCTION-FROZEN | モデル | models/ten-year-completed-model.txt, models/ten-year-runner-feature-state.json.gz, config/ten-year-completed-model.json | 現行凍結10年モデル。変更禁止。 |
| RESEARCH-LEARNED | モデル | run 47662436242 | 学習期間6/12/24か月×2条件×12月×6券種=432学習済みファイル。 |
| RESEARCH-MECHANISM | モデル | run 47742353331 | 55項目の学習済み432ファイル。 |
| RESEARCH-ROI | 検証成果 | run 47650384248,47653041481,47656469136,47658978652,47660836592,47662436242,47728777345,47742353331 | 候補、月別・年別回収率、払戻台帳、比較結果、学習済み成果。再計算・再学習する前に確認。 |
| RECOVERY-HISTORY | 補完履歴 | run 47632032367,47636985357,47648685510 | 過去の取得・補完・不整合監査。最終正本を優先、履歴と混ぜない。 |

## 収集スキーマ
- レースカレンダー: raceId,raceDate,venue,raceNo,raceName,startTimeJst,surface,distanceM,originalTickets。
- 出走馬: horseNo,frameNo,horseName,sexAge,assignedWeight,jockey,trainer,horseWeight,weightChange,popularity,winOdds,finishPosition,timeText,final3f,runnerStatus。
- 後期D1レース詳細: raceId,raceDate,venue,meetingNo,meetingDay,raceNo,resultUrl,status,raceName,conditions,surface,distanceM,weather,trackCondition,direction,startTimeJst,refunds。
- 払戻の主キーは raceId,betType,正規化したcombination。payoutYen は100円あたり。人気・オッズ・着順・タイムは保存されていても、予想時に使ってよい時刻が確認されない限り、現在レースの予想入力には使わない。
- 旧公開予想は betType,combination,officialOdds,returnLightYen。1,000円×2点の旧モデル。学習済みデータ内の回収率を未知期間の実績と呼ばない。
- 未充足: 過去全レースの6券種発走15分前の全組合せオッズ、発走前取得時刻の完全な証跡、全期間コーナー通過順位・区間ラップ、調教・健康状態、馬場詳細の全件完全性。実際に保有する一部データは削除せず、欠損は項目単位で明記する。
- 79レース（2016年37、2017年5、2019年37）はユーザー承認済みの回収率検証除外。データそのものを除外・削除しない。再取得は新規指示がない限り行わない。
- 2020-03-29中山は降雪で2Rだけ実施、残りは3/31。2026-09-21中山は中止、9/22に代替開催。中止は実開催に数えない。

## 開発前の必須手順（重複取得禁止）
1. この正本を読み、archive/race-data の data-archive/catalog.json と各 manifest を確認。
2. 既存Gitファイル、正本スナップショット、過去の加工結果・学習済みモデルの順に再利用。artifact を直接探し直さない。
3. restore-race-data-archive.py で指定の artifact ID をローカルへ復元し、SHA-256を検証する。保存済みのソースを上書きしない。
4. 新規取得が必要な場合は日付・raceId・項目・欠損理由を差分台帳に明示。再取得禁止の既存キーを先に除外。公式取得済みキーを再取得しない。
5. 加工・学習・検証は元データと別保存。同一入力ハッシュ・コード・設定の成果が存在するなら再利用。検証結果の上書き、旧買い目書換え、無根拠な欠損埋め禁止。
6. 新しい成果を同じ content-addressed archive へ追加するまで完了扱いしない。永続保存は Git ref が維持されている限り。GitHub障害・削除等に対する絶対保証ではない。
7. アーカイブ完了は archive/race-data のコミットと内容SHA検証・復元確認をもって判断し、実行開始や期限付きartifactだけで完了としない。

## ユーザー選定・凍結モデル（2026-12-08）
- 正本ID `RT-20261208-CASE95-W12`。`config/user-selected-frozen-model.json` を最初に参照。
- 固定保存ブランチ `models/frozen-case95-20261208` / commit `bc30be82e5e0bc79507f6574f1dfe26ac63ea26d`。固定ルール・学習済み123ファイル・過去の予想と払戻・年月別成績のSHA-256一覧を保存済み。保存済みルールの再選別・重複学習・上書き禁止。
- 回収率1450.4203016599724%は全期間適合の研究結果で、本番運用・将来回収率を示さない。期間ごとにルール再作成した別モデルと混同禁止。本番変更未実施。
