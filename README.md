# RNVP Realtime Video Communication Engine

**G4-05継続（2026-10-21・E060、到着→完成→復号→認識→制御のライブ表示を実装）。** 実イベントの段階別件数・画像ID・日本語の待機/停止理由・表示画像の現在年齢・生成/UDP適用指令を表示。16部品検査、Release、20秒×2回の実画面往復と保存ログ照合が合格。実復号592/593枚、認識591/592枚、画像使用判断397/397回。研究比較0回、E059封印は維持。G4 HOLD・既定OFF、28/38・G4 4/5・ゲート4/7・G5未実行。[意図・表示の読み方・次工程](docs/Reach_RT_Live_Pipeline.md)、[監査結果](artifacts/reach_live_pipeline_20261021/verification/live_audit.json)。

**G4-05継続（2026-10-16・E059、未復号7画像の保存ログ診断とOFF／ON一組比較の条件固定を完了）。** 初期IDR待ち1、参照回復IDR待ち5、入力後frame-gap破棄1。全7画像は期限内完成・CRC/NAL検査合格、5画像は入力判定時に200 ms超過。E058同一EXE/DLL・共通条件で待機フラグだけを変えるOFF→ON各60秒の計画と判定項目を封印。追加試行0・再ビルド0・C++変更なし、比較未実行。G4 HOLD・既定OFF、28/38・G4 4/5・ゲート4/7・G5未実行。[原因・実装意図・比較条件・次工程](docs/Reach_RT_Delta_Decode_Plan.md)、[準備結果](artifacts/reach_delta_decode_plan_20261016/verification/prepared_01/report.json)。

**G4-05継続（2026-10-16・E058、通常画像の到着継続待ちを明示OFF／ONへ接続）。** 再送要求の178 ms締切と、断片保持の190 ms期限を分離。両群common_v1必須・省略時OFF。C++12,599検査（新規118）・Release合格。ONの12秒1回で待機22画像→期限内完成13→実復号6→認識5→制御2、期限破棄9。全統合監査合格、追加再試行0。性能比較は未実施、G4 HOLD・既定OFF、28/38・G4 4/5・ゲート4/7・G5未実行。[実装意図・構造・次工程](docs/Reach_RT_Delta_Passive.md)、[最終判定](artifacts/reach_delta_passive_20261016/verification/final_01/report.json)。

**G4-05継続（2026-10-16・E057、実行環境の切り分けと共通ログ統合確認を完了）。** 同一EXE・DLL・設定を通常の非管理者環境で実行すると映像出力・終了処理が正常化。AppContainerを映像開始前に検出する二重ガードと停止段階別記録を追加。修正版12秒1回で撮影/符号化360/360、実復号200、予約/解放325/325、pacer受付/終端1,247/1,247、全監査合格。環境診断を含む実通信は12秒×2回、再試行0。個別の無効ハンドル値・スタックは未特定。共通基盤の統合保留を解除、G4 HOLD・既定OFF、28/38・G4 4/5・ゲート4/7・G5未実行。[実装意図・根拠・次工程](docs/Reach_RT_Common_Runtime.md)、[最終判定](artifacts/reach_common_runtime_20261016/verification/final_01/report.json)。

**G4-05継続（2026-10-16・E056、比較共通の計測・期限検査・容量制限を実装）。** 受信/処理/公開判定時刻、190 ms等号拒否、16枚・8 MiB予約上限、pacerの個別終端理由を明示設定へ接続。C++12,481検査・Releaseビルド・部品イベント監査・7改変検査合格。12秒の実アプリ確認1回は0xC0000008で異常終了、共通CSV未保存のため統合未合格。再試行0。通常画像の待機延長は未実装、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD・既定OFF。[実装意図・限界・次工程](docs/Reach_RT_Receiver_Common.md)、[部品合格と統合失敗の判定](artifacts/reach_receiver_common_20261016/verification/final_01/report.json)。

**G4-05継続（2026-10-05・E055、通常画像の到着継続待ちと再送要求期限の比較設計を完了）。** 撮影時刻既知の非IDRで、再送要求を止めても190 msまで元断片を待つ案を固定。200 ms制御期限・既存IDR待機は維持。受信/処理時刻・pacer破棄理由・ハード期限・16枚/8 MiB予約上限を両群の共通土台にする。設計モデル19状態・5容量境界・不正断片数2件が合格、C++接続・実復号は未検証、追加試行0。28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD・既定OFF。[意図・比較条件・境界・次工程](docs/Reach_RT_Delta_Passive_Design.md)、[設計モデルの結果](artifacts/reach_delta_passive_design_20261005/verification/design_01/checks.json)。

**G4-05継続（2026-10-05・E054、元断片の到着・回復期限・参照断絶の保存ログ照合を完了）。** 追加試行0回、C++・期限変更なし。対象25画像は早期破棄15・190 ms期限破棄9・完成後の参照不足1。保持送信した元データ38断片は全て受信記録あり、26断片は破棄記録後の中継送出。参照断絶7件の先頭画像すべてで早期破棄が先行。個々の受信時刻は未記録のため、同時刻・前送出を区別して断定を避けた。171既存ハッシュ・6,274パケット照合・6境界/3負の検査が合格。28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD・既定OFF。[構造・根拠・次工程](docs/Reach_RT_Arrival_Deadline.md)、[診断画面](artifacts/reach_arrival_deadline_20261005/verification/analysis_01/index.html)。

**G4-05継続（2026-10-05・E053、管理情報保持OFF/ONの同条件一組比較を完了）。** 同じEXE・DLL・外生回線条件で各60秒一回、両試行の全監査合格。元断片の管理情報なし拒否は17→0件、ONで31画像を保持し62断片を送信。一方、作業13.05→14.79秒、実復号1,647→1,635枚（0〜60秒未満）、継続参照断絶7→7件、全IP量約2.32%増。保持して元データを送った25画像の実復号0枚。性能改善未認定、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD・既定OFF。[意図・条件・結果・次工程](docs/Reach_RT_Flight_Pair.md)、[比較画面](artifacts/reach_flight_pair_20261005/verification/paired_01/index.html)。

**G4-05継続（2026-10-05・E052、送信中画像の管理情報寿命を整合）。** 候補4枚とは別に最大16枚の送信検査用台帳を追加。元データ・FECの一意な送信成功を追跡し、完了・200 ms期限・世代/ストリーム変更等で解放する。11,873件のC++検査、Releaseビルド、12秒×1回の実通信と独立監査、6改変検査が合格。34画像を保持して67断片を送信、31画像は完了・3画像は期限で解放。性能比較は未実施。28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD・既定OFF。[実装意図・結果・次工程](docs/Reach_RT_Flight_Metadata.md)、[監査結果](artifacts/reach_flight_metadata_20261005/verification/smoke_01/report.json)。

**G4-05継続（2026-10-05・E051、保存ログの減速・符号化・滞留照合を完了）。** 新規実通信0回。開始2秒までの実減速は従来5回／新設定4回で、毎更新の減速は成立せず。IP量増397,120 bytesは主に通常画像+207,723・IDR+204,482 bytesで、FECと再送は減少。復号17枚減は再構成4枚減と入力拒否13枚増に分解。継続した参照断絶10件の先頭欠落画像のうち9件で、同世代の後続4枚登録直後に管理情報なしで送信拒否され、固定4枚保持との寿命不整合に整合した。修正効果は未検証、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD・既定OFF。[根拠・構造・次工程](docs/Reach_RT_Pipeline_Diagnosis.md)、[解析画面](artifacts/reach_pipeline_diagnosis_20261005/verification/analysis_01/index.html)。

**G4-05継続（2026-10-05・E050、ランタイム封印済み一組比較を完了）。** 別ID `prepared_02`で2×60秒、基本・追加監査2/2合格、従来14.40秒／時刻分離13.35秒で作業成功。新設定は作業中の2.720・3.160秒に時刻を保持し、3.781秒に下限から回復した。ただし下限到達2.321／2.520秒で事前の「2秒未満」は双方未達。主判定未達と実発動を区別し、性能効果は未実証。全IP量約5.1%増、実復号1,663→1,646枚。E049起動失敗を別記、追加試行なし。28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD・既定OFF。[意図・構造・結果・次工程](docs/Reach_RT_Runtime_Pair.md)、[結果画面](artifacts/reach_early_pair_20261005/verification/prepared_02/final/index.html)。

**G4-05継続（2026-10-05・E049、一組比較は起動失敗で未完了）。** 初回の従来時計がDLL不足`0xC0000135`で計測開始前に終了。追加した実行準備処理でEXEだけを配置し、必須`dxcompiler.dll`と付随`dxil.dll`をコピーしていなかった。研究セッション0件・完走0試行、2条件目と再試行は未実行。停止規則に従って失敗を保持し、DLL配置・ハッシュ固定・読み込み検査を修正した。修正検査合格、同条件の`prepared_02`は準備だけ完了。性能・発動は未評価、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD・既定OFF。[原因・修正・次工程](docs/Reach_RT_Early_Pair.md)、[停止記録画面](artifacts/reach_early_pair_20261005/verification/paired_01/final/index.html)。

**G4-05継続（2026-10-05・E048、作業中の再検討を調べる診断条件を固定）。** 開始〜2秒の上り0.75 Mbps→6 Mbps、固定遅延10 ms・外生ランダム損失なし、T2中央姿勢、従来時計／時刻分離各60秒一回の予定を封印。実制御器の固定入力3ケース・120更新と発動判定9境界が合格。今回のロボット実通信0回、実アプリ再ビルドなし。回線制限が送信側キュー滞留を生むことは未確認であり、作業中の発動・性能効果は未評価。次は封印した一組だけを実通信し、未発動・悪化を残す。既定OFF、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD。[条件・意図・判定規則](docs/Reach_RT_Floor_Diagnostic.md)、[条件画面](artifacts/reach_floor_diagnostic_20261005/verification/frozen_01/index.html)。

**G4-05継続（2026-10-05・E047、速度下限の滞留判定と増速再検討時刻の分離を完了）。** 混雑観測・実速度変更・再検討時刻を分け、下限でキュー滞留だけの場合は再検討時刻を保持する比較設定を追加。損失・通知断と回復条件は維持。1,001ネイティブ検査、限定3×60秒の基本/追加監査、8ログ改変検査が合格し、全3試行で作業完了。ただし新規則の発動6回は全て作業完了後であり、従来14.49秒／新設定13.30秒の差を効果としない。全IP量約14.3%増、キュー損失15→23件も記録。既定OFF、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD。[実装・結果・次工程](docs/Reach_RT_Floor_Recheck.md)、[結果画面](artifacts/reach_floor_recheck_20261005/verification/targeted_01/final/index.html)。

**G4-05継続（2026-10-05・E046、保存ログの応答診断完了）。** 新規実通信0回・C++/既定設定変更なし。通知検証のみで4.020〜12.700秒の1 Mbps継続、下限のまま増速待ち更新14回、待ち時間条件が残る更新11回を確認。共通0〜10秒の送信待ちp95は従来73.4→通知検証104.1 ms、画像期限切れ指令8→47件。受信訂正19/27件は全て同じ通知バッチ内であり、40 ms待機の追加価値は未確認。境界6・改変4検査と入力/時刻照合合格。因果効果は未確定、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD。[診断・根拠・次工程](docs/Reach_RT_Sender_Response.md)、[時系列画面](artifacts/reach_sender_response_20261005/verification/analysis_03/index.html)。

**G4-05継続（2026-10-05・E045、実送信による欠落通知検証とIDR保護限定を完了）。** 送信成功履歴・40 ms訂正待ち・部分送信画像の期限審査を独立設定として接続。978ネイティブ検査、限定4×60秒の基本/追加監査、10ログ改変検査が合格し、全4条件で作業完了。正常は履歴外欠落364件を除外し3.5 Mbpsを維持。小キューの従来/通知検証/限定保護併用は11.45/17.05/13.15秒で、全面的性能改善とはしない。既定OFF、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD。[意図・構造・結果・次工程](docs/Reach_RT_Feedback_Validation.md)、[結果画面](artifacts/reach_feedback_validation_20261005/verification/targeted_01/final/index.html)。

**G4-05継続（2026-10-04・E044、混雑制御とIDR切替保護を実装・検証完了）。** 受信済み通知・ローカル送信待ちによる速度制御と符号化量の連動、40 ms以内の旧世代送信保護を独立設定として追加。930ネイティブ検査・限定4×60秒の基本/追加監査・7ログ改変検査が合格。小キューOFF/混雑のみ/両対策は実復号370/1,602/1,554枚、キュー損失1,444/13/12、作業は未完了/13.59秒成功/14.81秒成功。IDR保護の上乗せは時間・復号で悪化も残る。正常の欠落通知56件に実送信台帳の対応がなく、減速根拠の精査が必要。既定OFF、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD。[意図・構造・結果・限界](docs/Reach_RT_Sender_Control.md)、[結果画面](artifacts/reach_sender_control_20261004/verification/targeted_01/final/index.html)。以下は以前の版の履歴。

**G4-05継続（2026-10-04・E043、改良pacerと要求保留の組合せ検証完了）。** E042の実C++を固定し、各60秒の限定3試行を実施。基本・追加監査3/3合格、正常ONは作業成功。小キューの保留OFF/ONは実復号397/443枚、認識351/390枚、移動269/301件、撮影基準の遅い要求77/0件、作業は両方未完了。保留119画像中23画像が後で完成。ONの断絶60世代中54世代で最初の欠落画像にキュー損失を確認した。回復待ち最大は2.495→3.566秒と悪化も残る。各1回で優位性未認定、既定OFF、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD。[意図・原因・限界](docs/Reach_RT_Combined_Continuity.md)、[結果画面](artifacts/reach_pacer_deadline_20261004/verification/combined_01/final/index.html)。 以下は以前の版の履歴。

**G4-05継続（2026-10-04・E042、送信待機・滞留と要求直前検査の改善完了）。** 高分解能待機、未送信断片の待ち時間削減、ロック取得後・課金確定前の期限再検査と専用ログを実装。901検査合格、限定3×60秒は基本・追加監査3/3合格。正常の間隔ONは成功、小キューOFF/ONの実復号88/408枚、移動指令57/272件、作業は両方未完了。期限切れ要求1件を課金せず抑止。最終検査後のOS復帰時刻超過2 µsが1件、未知撮影時刻の仮期限問題も残る。新設定既定OFF、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD。[意図・構造・限界](docs/Reach_RT_Pacer_Deadline.md)、[結果画面](artifacts/reach_pacer_deadline_20261004/verification/targeted_01/final/index.html)。


**G4-05継続（2026-10-04・E041、要求保留と送信間隔の独立比較完了）。** 撮影時刻不明時の欠落要求保留を断片保持とは独立に接続し、IPサイズによる送信間隔を別設定で実装した。ネイティブ1,548検査合格。各60秒の限定5試行を完走、基本計測5/5・追加締切監査4/5。正常の保留OFF/ONは両方成功。小キューの保留ONは52保留画像中24画像が後で完成したが、基準/保留の実復号は49/49枚で作業改善未認定。送信間隔のみONはキュー損失0でも実復号0枚に悪化し、要求用余裕を7 µs下回る通知1件も保存。新設定の既定OFF、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD。[意図・構造・負の結果](docs/Reach_RT_Hold_Pacing.md)、[結果画面](artifacts/reach_hold_pacing_20261004/verification/factors_01/final_analysis/index.html)。


**G4-05継続（2026-10-04・E040、IDR後の断絶原因と仮期限の検討完了）。** 保存2試行でIDR受理12世代を追跡し、全世代で最初の欠落非IDR画像にキューあふれと再構成失敗を確認。元の欠落通知2,600件を5規則で再分類した。固定40 ms余裕でも遅い要求が1件残り、60 msは今回0件だが一般保証なし。撮影時刻が分かるまで要求を保留する案は遅い39件を含む199件を抑止し、期限内160件も対象になる。比較モデル18境界検査合格、新規実通信0回、実アプリ変更なし。次は未知時の要求保留と参照画像列のペーシングを独立に比較する。28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD。[原因・根拠・実装方針](docs/Reach_RT_Continuity_Deadline.md)、[解析結果](artifacts/reach_continuity_20261004/verification/study_02/index.html)。 以下は以前の版の履歴。

**G4-05継続（2026-10-04・E039、小キューの順序と欠落ACK締切を整理）。** 周期NACKと最終断片の欠落ACKを共通の送信前検査へ接続。境界・回帰1,480検査、合成UDP2ケース、保存列4比較が合格。小キューRの実通信は20/80 ms各60秒の計2試行に限定し、両試行の計測監査合格。実復号4→38枚、認識3→28枚、追越しIDR破棄7→1枚となったが、作業成功0/2。全2,600欠落通知の承認経路を確認した一方、先頭断片がない場合の仮期限には遅めの通知が39件残った。時刻監査の原点誤りを修正し、過去を含む6ケース再監査・負の検査を完了。既定20 ms・到着待ちOFF、28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD。[実装意図・境界・実測・限界](docs/Reach_RT_Order_ACK.md)、[結果画面](artifacts/reach_order_ack_20261004/verification/small_01/final/index.html)。 以下は以前の版の履歴。

**G4-05継続（2026-10-04・E038、実デコーダ接続と限定4試行完了）。** 到着継続待ちを明示的なOFF/ON設定へ接続。正常・上り100 ms遅延の各一組が全監査合格・作業成功。遅延はOFF 25.65秒／ON 13.28秒、ONの待機IDR 34枚中31枚が実復号、21枚が認識採用。正常は待機0件であり時間差を直接効果としない。各一組の接続確認で優位性は未認定、既定OFF・190/20設定と制御期限200 msを維持。単体・回帰1,408検査合格。全体28/38・G4 4/5・ゲート4/7・G5未実行、G4 HOLD。[意図・構造・条件・限界](docs/Reach_RT_Passive_Live.md)、[結果画面](artifacts/reach_passive_live_20261004/verification/paired_01/final/index.html)。 以下は以前の版の履歴です。

**2026-10-03・E037：IDRの参照回復と制御画像の期限を分ける検討を完了しました。** 新規実通信は0回。保存4条件で期限・順序待ち・到着継続待ちを比較し、ネイティブ28検査に合格。190 msの保持上限を維持しても、再送締切後の到着を待つことで遅延Rの期限内連続参照候補が1,017→1,594枚となりました。これは実復号・作業成功ではありません。小キューRは順序待ち、B1はIDRの送信見送りが別の課題です。試作は既定で無効、アプリの190/20設定は維持。G4はHOLD、28/38・G4 4/5・G5未実行。[検討結果](artifacts/reach_reference_deadline_20261003/verification/final_02/index.html)／[意図・構造・限界・次工程](docs/Reach_RT_Reference_Deadline.md)。以下は以前の固定版の結果です。

**2026-10-03・E036：100 ms遅延下の復号と位置再取得を改善しました。** 研究用の再構成期限を撮影時刻基準で扱い、画像列の欠落箇所だけ最大20 ms待つ処理を追加。代表6試行のみ実施し、全計測監査合格、正常T2と遅延T2はR/B1とも成功（計4/6）。小キュー複合障害は復号出力が両方式0枚で未解決。正常Rの完了時間悪化も保持しています。G4はHOLD、28/38・G4 4/5・ゲート4/7・G5未実行。[結果画面](artifacts/reach_recovery_20261003/verification/final_01/index.html)／[実装意図・条件・悪化・次工程](docs/Reach_RT_Recovery_Improvement.md)。次はIDRと後続画像の回復を画像単位に診断し、参照回復期限と制御採用期限を分けて検討します。以下は以前の固定版の結果です。

**2026-10-03・E035：撮影時と制御時の不確かさを分け、標準経路28試行の監査が合格しました。** 画像年齢で増える向きの誤差と、指令待ち・制動中の旋回を停止・壁余裕の判定へ反映しました。正常18姿勢・通信断4条件は作業成功、実移動中の指令生成6,008件・適用30,187件で範囲超過0件。単体・回帰14,813検査合格。ただし計画30試行は有効完走28・ソフトウェア経路の無効1・停止規則による未実行1で未完了です。有効完走の作業成功24/28、複合障害・100 ms遅延は両方式とも未完了。G4はHOLD、全体28/38・G4 4/5・ゲート4/7・G5未実行。[結果画面](artifacts/reach_pose_time_20261003/verification/final_01/index.html)／[実装意図・反例・条件・次工程](docs/Reach_RT_Temporal_Uncertainty.md)。次はソフトウェア経路の遅延と、遅延・小キュー下の復号／再取得を診断します。以下は以前の固定版の結果です。

**2026-09-30・E034：既知マーカー配置で、精度の判定を維持した作業回復を確認しました。** 正常18初期姿勢・走行中の7秒通信断4条件はすべて作業成功。実通信26試行の計測監査が合格し、採用観測35,858件の誤差余裕超過は0件です。ただし複合障害は両方式とも未完了で、作業成功は24/26、G4はHOLDです。[結果画面](artifacts/reach_observability_20260930/verification/final_01/index.html)／[実装意図・条件・失敗・次工程](docs/Reach_RT_Observability_Recovery.md)。全体28/38・G4 4/5・ゲート4/7・G5未実行。次は小キュー・容量変動下の参照回復とモデル適用範囲を確認し、新配置で各条件10対応組を予備比較します。以下は以前の固定版での結果です。

**2026-09-30：位置推定の誤差過小評価へ対策を実装しましたが、正常作業も停止するためG4はHOLDです。** 四隅の画像誤差を±1画素と仮定し、矛盾しない位置・向きの範囲から誤差余裕を計算します。保存四隅66,322観測では旧余裕超過25件に対し新超過0件。新規の60秒×8試行も余裕監査に合格しましたが、作業成功は0/8で、作業機能の回復は未達です。[実装意図・構造・条件・負の結果](docs/Reach_RT_Pose_Uncertainty.md)。1画素は条件付きの開発仮定であり実機保証ではありません。次は観測情報を増やす、または検証した根拠で範囲を狭め、作業成立を回復する工程です。旧結果は以下に保持し、新版へ合格を引き継ぎません。

**2026-09-27：G4-05の予備実験は3条件各10対応組、計60試行を完了。終了判定はHOLDです。** 同期ログ保存を計測経路から分離し、全試行で60秒・撮影1,800枚を記録しました。撮影キュー最大1枚、符号化入力待ち最大17.262 msで、旧滞留は再発していません。ただし位置推定誤差の余裕超過が5試行（R 4、B1 1）あり、失敗として保持しています。[結果画面](artifacts/reach_g4_pilot_20260926/verification/completion_decision_01/index.html)／[実装意図・原因の確度・次工程](docs/Reach_RT_Pipeline_Stability.md)。現在28/38、G4 4/5、ゲート4/7。次は認識の不確かさの修正と再検証。G5未実行、優位性は未認定です。以下のG4-04結果は当時の証拠として保持します。

Reach-RTは**G4-04「厳密解との比較・アブレーション」完了**です。同じ候補に対する復号・作業情報の寄与と、小規模厳密解に対する短期選択の損失を比較できるようにしました。実通信104試行の計測監査、同一状態8,028問の再評価、単体3,080検査と旧方式の回帰が合格しました。

[実装意図・結果・限界](docs/Reach_RT_G4_Comparison.md)、[条件別の結果画面](artifacts/reach_g4_comparison_20260925/verification/final_01/index.html)、[完了判定](artifacts/reach_g4_comparison_20260925/verification/final_01/task_decision.json)、[実装進捗](docs/Reach_RT_Implementation_Progress.md)を参照してください。通常T1では両情報版が完了し共通情報版は未完了、通常T2では両情報版のほうが遅い結果でした。各条件1回の探索比較で、優位性は未認定。有限モデルでは160比較中78で短期選択が厳密解を下回り、最大差は成功確率7.03125ポイントでした。**G4は4/5、全体28/38項目、研究ゲート4/7。次はG4-05「予備実験の終了判定」**です。[G4-03の周期・代替処理](docs/Reach_RT_G4_Scheduler.md)、[G4-02校正の負の結果](docs/Reach_RT_G4_Prediction.md)、[G4-01実行層](docs/Reach_RT_G4_Actions.md)は当時の証拠として保持しています。

検証画面は`tools/open_reach_verification.cmd`をダブルクリックすると開き、上部の**G4-04 比較／G4-03 選択／G4-02 予測**ボタンで切り替えられます。[検証ページ](docs/Reach_RT_Verification.html)からも開けます。保存結果の閲覧で、実験を再実行しません。

**Visual StudioでCtrl+Shift+B → F5 → 左側Network Lab上部の「Research Live - T2」**を押すと、受信映像・認識・仮想ロボットが動く研究画面へ切り替わります。**「通常画面へ戻る」**で戻れます。同じプロセス内で切り替えるため、F5のデバッグを継続できます。ライブはG4-04両情報版のT2・20秒。途中で戻った実行は中断として記録します。[ライブ切替の実装・操作](docs/Reach_RT_Live_Switch.md)。

保存済み結果は、その下の「Reach-RT Results」から開きます。F1でUIを隠しても左上に両方のボタンが残ります。スタートアッププロジェクトは`GE3`です。[操作と確認範囲](docs/Reach_RT_Verification.md)を参照してください。

`tools/open_reach_app.cmd`は以前の結果閲覧版を起動する補助ファイルです。今回のライブ切替はVisual Studioから再ビルドして使ってください。

個別の画面を見る場合は、エクスプローラーで`tools`フォルダーの次のファイルをダブルクリックしてください。

- `open_reach_g4_comparison.cmd`：今回のG4-04比較結果。条件別の成功・時間・通信量、同一候補の判断差、厳密解との差を表示。
- `open_reach_g4_scheduler.cmd`：前工程G4-03検証結果。条件を選び、判断の列をクリックして選択・代替理由を確認。
- `open_reach_g4_scheduler_live.cmd`：G4-03の研究モードを20秒実行し、受信映像・認識・仮想ロボットの状態を表示。
- `open_reach_g4_prediction.cmd`：前工程G4-02の校正・誤差の結果を表示。
- `open_reach_g4_prediction_live.cmd`：G4-02の研究モードを20秒実行。受信映像・認識・ロボット位置等を表示し、終了後も閉じるまで画面を保持。途中で閉じると中断扱いになる。

`GE3.exe`の通常起動は従来の映像通信モードです。候補ごとの予測値を並べるライブUIは未実装で、予測値は実行ログへ保存します。新しい起動ファイルのGUI目視確認は未実施です。

C++ / DirectX 12 / Media Foundationで構築した、低遅延映像通信エンジンです。
独自UDPプロトコル`RNVP`により、カメラ映像または生成映像をH.264/MJPEG/Rawで送受信し、パケット欠損、ジッタ、再送期限、表示期限、エンコード負荷、デコード負荷を観測しながらQoEを守ることを目的にしています。

本プロジェクトは、単に映像を送るデモではなく、リアルタイム対戦・遠隔操作・低遅延映像共有で必要になる「古い完全フレームより新しい有効フレームを優先する」通信制御を実験できるネットワーク基盤です。

## Portfolio Highlights

- 独自UDPプロトコル`RNVP v1`を設計し、44byte固定ヘッダ、frame/chunk/sequence/stream/codec metadataを明示化。
- H.264 Annex-B access unitをRNVPで転送し、SPS/PPS/IDR同期、CRC検証、NAL整合性チェックを実装。
- ACK/NACK、deadline-based selective retransmission、XOR FEC、jitter buffer、display-deadline dropを組み合わせた低遅延回復制御。
- TransportFeedback、RTT、packet loss、jitter、queue delay trendを用いた帯域推定とQoE/Deadline adaptive control。
- packet pacingによりフレーム単位のburst送信を平滑化し、repair packetには優先度とdeadlineを付与。
- CSV/JSON/Markdown形式で実験ログを出力し、AB比較、FEC効率、NACK期限切れ、H.264同期リスクを分析可能。
- DirectX 12レンダリング、パーティクル、ポストエフェクト、低遅延present、カメラキャプチャを含む実アプリ上で検証。

詳細仕様: [RNVP v1 Protocol Specification](docs/RNVP_v1_Protocol_Spec.md)

## Architecture

```mermaid
flowchart LR
    Camera["Camera / Generated Frame"] --> Capture["Media Foundation Capture"]
    Capture --> Preprocess["Resize / NV12 Prepare"]
    Preprocess --> Encoder["H.264 / MJPEG Encoder"]
    Encoder --> AU["Access Unit Metadata\nPTS / CRC / SPS-PPS / IDR"]
    AU --> Packetize["RNVP Packetizer\nFrame / Chunk / Sequence"]
    Packetize --> FEC["XOR FEC\nGroup Parity"]
    Packetize --> Pacer["Packet Pacer\nBitrate / Deadline / Priority"]
    FEC --> Pacer
    Pacer --> Sim["Network Simulator\nLoss / Delay / Reorder / Duplicate"]
    Sim --> UDP["UDP Socket"]
    UDP --> Receiver["RNVP Receiver"]
    Receiver --> Reassembler["Frame Reassembler\nACK / NACK / FEC Recovery"]
    Reassembler --> Jitter["Jitter Buffer\nDisplay Deadline"]
    Jitter --> Decoder["H.264 / MJPEG Decoder"]
    Decoder --> Upload["Texture Upload / Color Convert"]
    Upload --> Render["DirectX 12 Renderer\nScene / VFX / Present"]

    Receiver --> Feedback["ACK / TransportFeedback / Control"]
    Feedback --> Controller["QoE / Deadline Adaptive Controller"]
    Controller --> Encoder
    Controller --> Pacer
```

## Core Components

| Area | Main files | Role |
| --- | --- | --- |
| Protocol | `network/PacketProtocol.h` | RNVP header, ACK, Ping/Pong, Control, TransportFeedback, FEC payload definitions |
| Sender | `network/NetworkManager.cpp` | RNVP packetization, sent-frame history, selective retransmission, FEC, pacing integration |
| Receiver | `network/UdpReceiver.cpp` | UDP receive loop, ACK/NACK/control feedback, transport feedback batching |
| Recovery | `network/FrameReassembler.cpp` | chunk reassembly, deadline NACK, FEC recovery, H.264 payload validation |
| Jitter control | `network/JitterBuffer.cpp` | release timing, stale-frame drop, ordered output |
| Adaptation | `network/AdaptiveStreamingController.cpp` | QoE scoring, bitrate/FPS/resolution decisions, congestion cause classification |
| Pacing | `network/PacketPacer.cpp` | media/repair packet pacing, queue deadline drop, pacing telemetry |
| Bandwidth | `network/BandwidthEstimator.cpp` | delivery rate, queue delay trend, RTT trend, jitter/loss trend |
| Codec | `network/H264Encoder.cpp`, `network/NetworkVideoReceiver.cpp` | Media Foundation H.264 encode/decode, low-latency codec settings |
| Reporting | `network/NetworkCsvLogger.cpp`, `network/NetworkExperimentReporter.cpp` | CSV/JSON/Markdown experiment output |

## Protocol Features

RNVP is frame-oriented, not byte-stream-oriented. Each frame is split into chunks and transmitted over UDP. The receiver reconstructs complete frames when possible, but stale or unrecoverable frames are dropped to protect interactivity.

| Feature | Implementation |
| --- | --- |
| Chunk metadata | `streamId`, `frameId`, `chunkIndex`, `chunkCount`, `sequence`, `sendTimeUs` |
| Low-latency recovery | deadline NACK, bounded selective retransmission, stale-frame rejection |
| FEC | group-level XOR parity, currently one missing chunk recoverable per protected group |
| H.264 safety | access-unit header, CRC32, IDR/SPS/PPS sync validation, Annex-B NAL validation |
| Congestion signals | packet loss, ACK missing rate, RTT, jitter, queue delay trend, delivery rate |
| QoE signals | displayed FPS, decode FPS, latency, deadline drops, output queue drops, freshness drops |
| Pacing | bitrate-based packet spacing, high-priority repair path, deadline drops for late queued media |

## Recent Log Evidence

直近の厳しめシナリオ`Custom_loss6_delay0-100_dup0_reorder6_burst0`では、約6% packet loss、0-100ms delay、6% reorderを想定しています。以下は60秒級ログの最終行から抜粋した代表値です。

| Log | Displayed | Avg FPS | Avg Latency | Loss | Deadline NACK | NACK Expired | Ack Stale | Late Repair | Pacing Max Queue | Cause |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `network_20260613_012223.csv` | 1173 | 19.12 | 102.99ms | 6.3% | 4372 | 421 | 5287 | 276 | 36.86ms | Loss |
| `network_20260613_012327.csv` | 1185 | 19.32 | 103.16ms | 6.2% | 4411 | 414 | 5325 | 264 | 42.58ms | Loss |
| `network_20260613_012431.csv` | 1171 | 19.09 | 103.31ms | 6.2% | 4444 | 417 | 5321 | 264 | 36.34ms | RecoveryDeadline |
| `network_20260613_015408.csv` | 1161 | 19.89 | 102.06ms | 6.2% | 4159 | 354 | 5035 | 252 | 37.57ms | RecoveryDeadline |

Interpretation:

- H.264低遅延配信は成立しているが、厳しいloss/reorder条件では表示FPSが約19fpsまで落ちる。
- `Deadline NACK`と`Ack Stale`が多く、修復要求の一部が期限切れまたは無効化されている。
- `Late Repair`が残っており、再送packetの到着価値をさらに判定する余地がある。
- `Pacing Max Queue`は30-40ms台で、送信burst制御は効いているが、厳しい条件ではRecoveryDeadlineが支配要因になる。

## AB Experiment Summary

### H.264 tiny-missing feasibility gate

Source: `network_logs/last_h264_adjusted_feasibility_10seed_ab_summary.json`

| Variant | Seeds | Displayed | QoE2 rows | QoE3 rows | Expired H.264 key | Late repair after completed | Tiny critical sent | Tiny critical skipped |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| off | 10 | 11867 | 88 | 3 | 693 | 3057 | 225 | 0 |
| on | 10 | 11909 | 90 | 4 | 614 | 3039 | 189 | 28 |
| delta | - | +42 | +2 | +1 | -79 | -18 | -36 | +28 |

Result:

- feasibility gateにより期限切れH.264 key frameは約11%減少。
- 一方でQoE2/QoE3の改善は明確ではなく、改善は「回復失敗の一部削減」に留まる。
- 次の課題は、key frame保護と再送価値判定を、よりframe type awareにすること。

### H.264 last-chance tiny key repair

Source: `network_logs/last_h264_last_chance_10seed_ab_summary.json`

| Variant | Seeds | Displayed | QoE2 rows | Expired H.264 key | Key emergency completed | Key emergency late completed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| off | 10 | 480 | 32 | 6 | 43 | 65 |
| on | 10 | 509 | 14 | 3 | 50 | 93 |
| delta | - | +29 | -18 | -3 | +7 | +28 |

Result:

- displayed framesとQoE2は改善。
- ただしlate completedも増えており、最後の救済は「効く場面」と「遅すぎる場面」の分離が必要。

## Demo Steps

### 1. Build

Visual Studio 2022で`TR2.sln`を開き、`x64`の`Debug`または`Release`で`GE3`をビルドします。

出力先:

```text
../generated/outputs/Debug/GE3.exe
../generated/outputs/Release/GE3.exe
```

### 2. Run default realtime demo

Visual Studioから`GE3`を起動します。カメラが利用可能な場合はMedia Foundation captureを使用し、利用できない場合は生成映像へフォールバックします。

### 3. Run H.264 low-latency mode

PowerShell例:

```powershell
$env:RNVP_CODEC='h264'
$env:RNVP_LOW_LATENCY_PRESENT='1'
..\generated\outputs\Debug\GE3.exe
```

### 4. Run automatic network experiment

```powershell
$env:RNVP_CODEC='h264'
$env:TR2_NETWORK_EXPERIMENT_AUTO='1'
$env:TR2_NETWORK_EXPERIMENT_SCENARIO='Custom_loss6_delay0-100_dup0_reorder6_burst0'
$env:TR2_NETWORK_EXPERIMENT_DURATION_SEC='60'
$env:TR2_NETWORK_EXPERIMENT_WARMUP_SEC='5'
..\generated\outputs\Debug\GE3.exe
```

### 5. Inspect logs

実行後、以下を確認します。

| File | Purpose |
| --- | --- |
| `network_logs/network_*.csv` | runtime telemetry, FPS, latency, loss, queue, encode/decode/present timings |
| `network_logs/network_events_*.csv` | key events and recovery-related events |
| `network_logs/frame_recovery_trace_*.csv` | per-frame recovery outcome, retransmit/FEC/NACK behavior |
| `network_logs/last_*_summary.json` | AB experiment summaries |

重要なCSV列:

- `receiveFps`, `decodeFps`, `displayFps`
- `currentLatencyMs`, `averageLatencyMs`, `currentJitterMs`
- `packetLossRate`, `missingPackets`, `sequenceGapPackets`
- `deadlineNackSentFrames`, `deadlineNackExpiredDroppedFrames`
- `retransmitLateAfterCompletedPackets`, `retransmitNotArrivedPackets`
- `pacingCurrentQueueDelayMs`, `pacingMaxQueueDelayMs`
- `h264EncodeMs`, `h264EncoderDelayMs`, `h264EncoderPendingFrames`
- `receiveFreshnessDroppedFrames`, `outputQueueDroppedFrames`
- `presentGpuWaitMs`, `presentMs`, `textureUploadMs`

## Current Engineering Assessment

Strengths:

- Transport, codec, renderer, telemetryが一体化しており、実アプリ上でネットワーク制御を検証できる。
- 低遅延通信に必要な「送る、待つ、直す、捨てる」の判断材料がログに残る。
- H.264 key frame / decoder sync / deadline recoveryまで観測しており、単純なUDPデモより深い。

Current limitations:

- 暗号化、認証、session id、capability negotiation、NAT traversalは未実装。
- congestion controlは実験段階であり、fairness、probe state、cwnd modelは今後の課題。
- XOR FECは軽量だが、burst lossや複数chunk欠損には弱い。
- H.264 key frame欠損時の同期復旧はまだ重く、stale ACK、deadline expired、late repairが残る。
- `NetworkManager`に送信、再送、FEC、adaptive FEC、ACK処理が集中しており、商用化には責務分離が必要。

## Roadmap

1. H.264 frame-type aware recovery
   - SPS/PPS/IDRを最優先保護し、P-frameはdeadlineに応じて捨てる。
   - key frame requestを状態機械化し、cooldown noiseとsync riskを分離する。

2. Unequal Error Protection
   - key frame、large AU、SPS/PPSに強いFECを割り当てる。
   - 通常P-frameは軽量FECまたは再送なしでlatencyを守る。

3. Production-grade congestion control
   - delay-based queue trend、loss-based backoff、probe-up/probe-downを明確に分ける。
   - pacing rate、repair budget、encoder bitrateを単一のbudget modelで管理する。

4. Security and session layer
   - session id、capability negotiation、authenticated control packet、replay protectionを追加する。

5. Maintainability
   - `NetworkManager`からRecoveryPolicy、FecPolicy、CongestionController、SessionManagerを分離する。
   - packet parser fuzz test、deterministic replay test、long-run leak testを追加する。

## Interview Summary

RNVP is a custom UDP-based realtime video transport built for interactive visual applications. It combines H.264 media transport, frame/chunk metadata, deadline-aware NACK, bounded retransmission, lightweight FEC, packet pacing, jitter buffering, transport feedback, bandwidth estimation, and QoE-driven adaptation.

The core design principle is that realtime video should not behave like a reliable file transfer. RNVP attempts to recover only the media that can still be displayed in time, and drops stale frames to preserve responsiveness.
