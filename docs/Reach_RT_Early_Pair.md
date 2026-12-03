# E049：固定した早期混雑・回復条件の一組比較 — 起動失敗で停止

2026-10-05（JST）。G4-05継続。**比較は未完了。起動試行1回、研究セッション0件、完走0試行、2条件目未実行、再試行0回。**

## 何を実行し、どこで停止したか

E048の固定計画、条件、ネイティブ実行ファイル、ソース、予測モデルのハッシュを照合し、従来時計OFF→時刻分離ONの2×60秒を実行するための`paired_01`を作成した。初回の従来時計のプロセスが、Windowsローダーの終了コード`3221225781 = 0xC0000135`で終了した。研究セッション・計測ログは作成されていない。

`run_reach_early_pair.py`の実行準備処理で、新しい出力先に`GE3.exe`だけをコピーし、必要なDLLを配置していなかった。**今回追加した実行準備処理の不備であり、通信条件や制御規則の性能を示す結果ではない。** `dumpbin /dependents`でEXEが`dxcompiler.dll`を直接参照していることを確認し、実行先で同DLLと付随する`dxil.dll`が欠けていることを確認した。

E048の[固定計画](../artifacts/reach_floor_diagnostic_20261005/verification/frozen_01/plan.json)にある停止規則 `Stop after first native/core failure and retain incomplete pair.` に従い、2条件目と再起動を行わなかった。初回失敗を削除・上書きせず、比較を完了した扱いにしない。

| 判定項目 | 今回の状態 |
|---|---|
| 研究条件・EXEの固定照合 | 合格 |
| 従来時計の起動 | DLL不足で失敗、セッションなし |
| 時刻分離の起動 | 未実行 |
| 計測の有効性 | 有効な研究計測なし |
| 作業中の下限到達・分岐・回復 | 未評価 |
| 作業成否・通信量・遅延 | 未評価。0秒成功や作業失敗として集計しない |
| 一組比較 | 未完了 |

初期の集計JSONの`task_success=false`は実行器の既定値であり、作業失敗の観測ではない。保存した初期集計を残したうえで、公開判定を`task_success=null`、機構評価を`null`、状態を`stopped_at_loader_failure`にした。性能値を補完・推定していない。

## 修正の意図と構造

今回の修正は実験の配置・起動前検査に限定する。アプリのC++、時刻分離の規則、EXE、E048の回線・予算・姿勢・順序・評価条件は変更していない。

- `reach_runtime_bundle.py`：前回正常起動した実行ファイルに付属する`dxcompiler.dll`と`dxil.dll`を配置する。内容の違う既存DLLを上書きしない。
- 実行準備：DLLのSHA-256と出典を計画へ保存し、比較の保存先にもコピーする。EXEだけでなく、このローカルランタイムも固定対象とする。
- 起動前検査：実行先と保存コピーのハッシュを照合し、Windowsで両DLLを読み込めることを確認してからGE3の起動へ進む。DLL確認自体はGE3を起動せず、ロボット・映像・UDP実験を行わない。
- 比較実行器：既存の基本監査に、固定要求設定との一致・pacer・要求期限・通知検証・時刻分離の監査を加える。失敗を検出した条件の後に、次の条件を自動実行しない。

DLL読み込み確認と、異なるハッシュの拒否検査は合格した。修正済み準備処理で、条件を変えずに別IDの`prepared_02`を作成・検証した。**`prepared_02`では実通信もGE3起動もまだ行っていない。** 全アプリの起動成功は未確認であり、DLL検査の合格を実験合格とはしない。

失敗時点の実行器は`paired_01/source`に保存されている。修正後の実行器は`prepared_02/source`へ保存し、元の計画・ソースハッシュを修正後に合わせて書き換えていない。起動マニフェスト・出力・DLL依存一覧・修正後検査を別の根拠として保存した。

## 現在地と次工程

**配置不備の原因特定・修正・起動前検査は完了。一組比較そのものは未完了。** 全体28/38、G4 4/5、ゲート4/7、G5未実行、G4 HOLD、時刻分離の既定OFF。

次は **G4-05継続「ランタイムを封印した同条件の一組比較」**。準備済み`prepared_02`を別の実行として明示し、E049の初回失敗も併記して、従来時計／時刻分離各60秒を行う。実行前にDLLと条件のハッシュを再確認する。今回の記録を差し替えず、未発動・性能悪化・起動／監査失敗を全て保持する。

## 証拠

- [停止・修正の結果画面](../artifacts/reach_early_pair_20261005/verification/paired_01/final/index.html)／[公開判定](../artifacts/reach_early_pair_20261005/verification/paired_01/final/decision.json)
- [初回実行報告](../artifacts/reach_early_pair_20261005/verification/paired_01/report.json)／[起動マニフェスト](../artifacts/reach_early_pair_20261005/runs/paired_01_early_coupled_joint_on/launch.json)
- [原因・修正検査](../artifacts/reach_early_pair_20261005/verification/paired_01/startup_diagnosis.json)／[EXEのDLL依存](../artifacts/reach_early_pair_20261005/verification/paired_01/exe_dependencies.txt)
- [次回用の封印済み計画・未実行](../artifacts/reach_early_pair_20261005/verification/prepared_02/plan.json)

実施した操作は、`paired_01`のprepare→run→finalize、原因診断・DLL配置修正、`prepared_02`のprepareのみ。`paired_01`の再実行や、`prepared_02`のrunは行っていない。

## プロの場での説明例

「固定条件の比較を開始しましたが、実験配置に必要なDLLが不足し、計測開始前に停止しました。これは実行準備の不備なので性能データに混ぜません。失敗時停止の規則に従って比較を中断し、EXEと同時に依存DLLも固定・検査する配置処理へ修正しました。失敗記録を残したうえで、次の実行を別IDで追跡します。」
