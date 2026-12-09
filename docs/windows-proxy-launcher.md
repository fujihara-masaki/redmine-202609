# Windows PowerShell 5.1 起動補助とVPN接続後の手順

正式な対象はWindows PowerShell 5.1。PowerShell 7の実行結果は5.1の検証結果と区別する。
初回導入・コード更新・GUI照合は[既存runbook](windows-quick2-verification-runbook.md)を参照する。
日常起動は `scripts/Invoke-RedmineReadonly.ps1` を `&` で呼ぶ。dot-sourceしない。

## 初回・再起動・更新の違い

初回だけvenvを作り、依存を導入し、存在しないconfigをひな型から作る。PC再起動後も
既存venvと接続確認済みconfigを使用する。configを再コピー・上書きしない。
コード更新はrunbookの停止条件付きgit/依存/テスト手順で行う。起動補助は自動git pull、
pip install、テスト、venv activation、config作成を実行しない。

wrapperは自分の配置場所からrepositoryを確定し、そこの `.venv\Scripts\python.exe` と
`config.toml` を使う。カレントディレクトリの別venv/configやグローバルPythonへは切り替えない。
明示した `ConfigPath` の相対パスもrepository基準。絶対パスも使用できる。
フォローの `FollowupConfig` も同じrepository基準で、別cwdからも固定のルールパスを使用する。
Python CLIを直接呼ぶ場合の相対パスはcwd基準なので区別する。
カレントディレクトリは変更しない。`OutputDir` は空でない絶対パスでrepository外を指定する。
repositoryと同一・子孫への出力は、ドライブ／UNC共有のルートを含めて拒否する。
exportでは文字列正規化に加え、Windowsのディレクトリハンドルから正規化した参照先を取得して
repositoryと比較する。ジャンクション、シンボリックリンク、8.3短縮名経由の内部出力も拒否する。
未作成の出力先は最も近い既存の親を解決し、未作成部分を比較用パスへ補う。
参照先を取得できない場合、アクセス拒否、壊れたリンク、既存ファイルを指定した場合は
固定分類 `ERROR: launcher output-path failed` で停止する。実パスや例外全文は表示しない。
この確認でディレクトリや出力ファイルは作成しない。CLIへ渡すパス・引数の仕様は維持する。
日本語、空白、丸括弧、末尾区切りを含むパスはnative引数へ渡す前に正規化する。
exportのprojectには確認済み数値IDを推奨する。project要素は既存resolveと同じ検証に限定する。

venvをactivateしなくても **.ps1にはExecutionPolicyが適用される**。

```powershell
Get-ExecutionPolicy -List
$PSVersionTable.PSVersion
```

会社の署名、実行許可、配布方針に従う。実行できなければ管理者に署名や配布方法を確認する。
管理ポリシーを迂回する起動方法やExecutionPolicy Bypass/Unrestrictedを標準手順にしない。

## モードと日常実行

`Inherit` が既定。プロキシ環境を変更せず、PACを追加評価せず、従来のRequests選択を使う。
**直接接続の強制ではない**。失敗しても自動でSystemへ切り替えない。

`System` は明示時だけ。VPNなどの接続状態を整えてから実行し、一回の実行中はネットワークと
configを変更しない。各起動のコマンドに応じてWindows/.NETの `GetSystemWebProxy().GetProxy()` を
評価する。checkはusers/current、exportはissues、resolve-projectは対象projectのURLで、
Redmineサブパスを維持する。checkで選んだプロキシをexportへ使い回さない。

```powershell
& .\scripts\Invoke-RedmineReadonly.ps1 -Command check -ProxyMode Inherit
$checkExit = $LASTEXITCODE
if ($checkExit -ne 0) { throw "check failed; stop" }

& .\scripts\Invoke-RedmineReadonly.ps1 -Command check -ProxyMode System
$checkExit = $LASTEXITCODE
if ($checkExit -ne 0) { throw "check failed; stop" }

# 完全な架空値。承認済み対象へ置き換える。
& .\scripts\Invoke-RedmineReadonly.ps1 -Command resolve-project -ProxyMode System -Project sample-project
$resolveExit = $LASTEXITCODE
if ($resolveExit -ne 0) { throw "resolve failed; stop before export" }

# 別ディレクトリからも、このrepositoryのvenv/configを使う。
& 'C:\ApprovedTools\redmine-readonly\scripts\Invoke-RedmineReadonly.ps1' -Command check -ProxyMode System
$checkExit = $LASTEXITCODE
if ($checkExit -ne 0) { throw "check failed; stop" }
```

CLIは `api_key_file`、`REDMINE_API_KEY`、非表示プロンプトのいずれかで認証する。
ローカルファイル方式の設定が有効なら、既存のコマンドで入力プロンプトなしに実行できる。
起動補助と事前確認helperはキーファイルを開かない。CLIは事前確認の完了後にキーを取得する。
設定と実機受入は[ローカルAPIキーファイルの運用手順](api-key-file.md)を参照する。

```powershell
# 完全な架空値。実行前に承認済みの対象・保存先へ置き換える。
$options = @{
    Command            = 'export'
    ProxyMode          = 'System'
    Project            = '123'
    OutputDir          = 'C:\ApprovedData\RedmineExports'
    Fields             = 'extended'
    IncludeSubprojects = $true
    IncludeJstColumns  = $true
    Status             = '*'
    # Tracker          = 2  # 必要時だけ承認済み数値IDを指定
}
& .\scripts\Invoke-RedmineReadonly.ps1 @options
$exportExit = $LASTEXITCODE
if ($exportExit -ne 0) {
    throw '実行に失敗しました。結果の照合には進まないでください'
}
```

`Command` はcheck / resolve-project / export / detect、`ProxyMode` はInherit / System、
`Fields` はbasic / extended（既定basic）。Projectはcheck以外で必須、OutputDirはexportで必須。
Fields、OutputDir、Status、Tracker、IncludeJstColumns、FollowupConfig、AsOfはexport専用。
`-IncludeSubprojects` はexportとdetectで使う。
Statusは既定 `*`、Trackerは省略可能な正整数。checkへProject、他コマンドへexport専用引数を
明示すると停止する。APIキー、URL、PAC、プロキシURI、任意実行先・任意CLI引数のパラメータはない。

`-FollowupConfig 'followup-rules.toml'` を指定した場合だけフォローを有効化し、`-AsOf '2026-10-23'`
で任意の基準日を渡す。AsOf単独、不正日付、フォローとStatusの `*` 以外は事前停止する。
ルールTOML内容はPython CLIが認証・通信前に一度だけ読み込み検証する。省略時のJST基準日は
CLI開始時に固定する。Inherit/Systemの照合・一時設定・復元・cleanup失敗時の契約は従来どおり。
発見日・区分・現在状態の手動受入、Windows実行例、〇の意味は[フォロー手順](followup.md)を参照する。
今回のフォロー対応についてDesktop 5.1/実QUICK2確認は別途実施し、過去のwrapper確認記録を流用しない。

`detect` は `-Action init|scan|status`、数値の `-Project`、承認済みのローカル絶対パス
`-StateDb` を指定する。起動前にDBの親フォルダーがリポジトリ外にあることを照合する。
`-HoldThreshold` はscanにだけ指定できる。事前検証の対象は全アクションで
`/users/current.json` と `/projects/{数値ID}.json`。initとscanは `/issues.json`、
`-IncludeSubprojects` 指定時は全アクションで `/projects.json` も含む。
Systemでは各URLの選択を評価し、すべて同じ経路を選び、Requestsと一致する場合に起動する。
選択が混在すると停止する。Windows 11・実QUICK2では、利用者がSystemモードで子孫を含む検出を確認した。
[PR-3aの実機検証結果](pr3a-operations.md#利用者による実機検証結果) · [PR-3aのWindows運用手順](pr3a-operations.md)

## 判定・競合・終了コード

| システム判定 | 起動前の照合 |
| --- | --- |
| PROXY | 絶対HTTP/HTTPS URI、ホスト・ポート、userinfo/query/fragment/制御文字/不要pathがないことを検証し、HTTPS_PROXYへ一時指定。そのvenvのRequestsが選ぶプロキシとの一致を要求 |
| DIRECT | Requestsも対象URLにプロキシを選ばないことを要求。既存設定と競合すれば停止 |
| null・例外・不正・非対応 | 判定失敗として停止。DIRECTへ置き換えない |

RequestsのSessionの環境設定取得・select_proxyを内部helperで再利用する。独自NO_PROXYパーサーは
使わない。NO_PROXY、ALL_PROXY、HTTP_PROXY、HTTPS_PROXY、大文字/小文字、Windows側の設定取得の
影響は実効選択で照合する。NO_PROXYを削除・設定せず、全プロキシを一括解除せず、trust_envや
CA設定を変えない。HTTPプロキシをHTTPSプロキシへ書き換えず、loopbackだけで可否を決めない。

方式Bを採用し、現在のPowerShell **Process** のHTTPS_PROXYだけを一時設定してtry/finallyで
元の存在状態と値へ戻す。固定Pythonと固定構造の引数配列をProcessStartInfoへ渡し、3つのコンソールハンドルを
継承して非表示入力を継続するため。.NET Framework用に各引数をWindows CRT規則でquoteし、
command shellは介さない。
User/Machine環境変数、Windowsプロキシ設定、レジストリ、VPN、Zscalerは変更しない。
実行中は同じPowerShellから他の処理を並行起動しない。捕捉できる例外・中断でも復元を試みるが、
強制終了やOS障害までfinallyの完了を保証しない。復元失敗は値を表示しない警告で通知する。

| 終了コード | 意味 |
| --- | --- |
| 既存CLIのコード | 実行直後のコードを保持。CLI失敗をcleanup成功で0へ変えない |
| 3 | wrapper入力・セットアップ・判定・整合性・起動の失敗。API実行へ進まない |
| 4 | cleanup失敗。CLIも非0ならそのCLIコードを優先し、cleanup警告を併記 |

PowerShellの引数bindingや実行ポリシーによる拒否は、wrapper本体へ入る前のPowerShellエラーである。
事前確認はURL/config path/proxy URIやhelper例外全文を表示しない。診断はモード、DIRECT/PROXY、
固定エラー分類だけ。既存CLIの認証ユーザー、project、成功時のファイルパス表示は維持し、
別ログへ複製しない。直接接続や別プロキシへの自動再試行はない。

認証、CAエラー、設定競合は管理者へ確認する。APIキー、実URL、PAC URL、実プロキシアドレスや
実データをGitHubへ貼らない。Zscaler停止、VPNルート変更、証明書検証無効化を対処方法にしない。
プロキシ資格情報の保存・Windows資格情報の新しい自動送信・NTLM/Kerberosライブラリは対象外。

## 今回の結果の読み込み

wrapperは呼び出し元の `$run` / `$data` を更新せず、結果を開かない。
export失敗時は停止する。成功時にCLIが表示した **今回のJSONパス** を明示指定する。
更新日時順で最新runを選ばない。新しいPowerShellセッションでは変数を再設定する。

```powershell
# 今回成功時のJSON: 表示のパスに置き換える（例は架空）。
$jsonPath = 'C:\ApprovedData\RedmineExports\run-example\issues.json'
Remove-Variable data -ErrorAction SilentlyContinue
try {
    $jsonText = Get-Content -LiteralPath $jsonPath -Raw -Encoding UTF8 -ErrorAction Stop
    $data = $jsonText | ConvertFrom-Json -ErrorAction Stop
    $run = Split-Path -Parent $jsonPath
    Get-Item -LiteralPath (Join-Path $run 'issues.csv'), $jsonPath -ErrorAction Stop
} catch {
    throw 'export成功後のファイル確認に失敗。件数・GUI照合には進まないでください'
}
$data.metadata
```

CSV/JSON生成、basic/extended、JST、上限、ページング、run公開は従来CLIに委譲する。
新しい出力ファイルや成功runは作らない。GUI照合はrunbookの条件・型・件数の確認に進む。

## 根拠・限界・検証

出力先の確認はhelper/PACより前とCLI起動直前に行う。Windows PowerShell 5.1の実ジャンクションで、
`GetFullPath` と `Resolve-Path` は別名を保持し、修正前の判定では架空ファイルをfixture内へ
書き込めることを再現した。`CreateFileW` でリンクを追跡し、`GetFinalPathNameByHandleW` の
正規化したNT参照先を比較するため、小さな同梱C#ソースを `Add-Type` で読み込む。
追加依存やvenv再構築は不要。読み込み・参照先取得に失敗しても、文字列比較だけへ戻さず停止する。

確認はその時点の状態に対するもの。事前確認中に観測した参照先変更は停止できるが、最終確認後や
CLIの出力処理中にジャンクション・リンク・親ディレクトリを変更する競合を原子的には防がない。
実行中はrepository、出力先とその親の移動・リンク変更を行わず、それらを第三者が変更できない
配置を使用する。継続的なハンドル固定やハンドル基準の出力処理は今回の変更に含まない。
実ネットワーク共有、DFSや別サーバ名／共有名による同一ストレージの別名は検証していない。
UNCルートの文字列境界テストは架空文字列で維持し、実共有へは接続しない。

利用者の既存CLIでの報告では、VPN接続中にRequestsがプロキシを選ばずtimeoutとなり、
Windows/.NETが対象URLに選んだプロキシを手動で一時指定するとcheckとextended/JST/子project包含の
exportが成功し、CSV/JSON・GUI照合も確認された。この報告は起動補助を使う前の手動指定時の結果である。
VPN製品/Zscalerの不具合、常にプロキシ必須、別ネットワークへの同一設定適用は断定しない。

OSによるPAC取得・評価、DNS通信が起きる場合がある。System事前確認は完全オフラインではなく、
Requests timeoutはPAC評価全体の時間上限ではない。helper自体はHTTP要求を送信しない。
ブラウザとの完全一致、PAC全候補・failover、実行中VPN切替、複雑なURL/queryごとのルール、
すべてのVPN/Zscaler構成は保証しない。リクエストごとの判定が必要なPACは別途設計対象。

追加PythonテストはHTTPを拒否してURL・URI・Requests実効選択を検査する。
`tests/windows/launcher.Tests.ps1` は追加依存なし。Windows CIでは `shell: powershell` で
Desktop 5.1を要求して実スクリプト/内部関数を実行し、件数不足やskipだけの成功を拒否する。
CIはPython 3.11と3.12のWindowsで、依存をグローバルではなくrepositoryのvenv内へ導入する。
fixtureは独立venvを作り、コピーしたsourceを先頭、親venvのsite-packagesを後へ明示参照する。
`venv --system-site-packages` は親venv内の依存を継承せず、base Pythonの依存を参照するため使わない。
`-I` とhelperのroot/source検証は維持し、fixtureの参照・依存をAPI実行前に固定フラグで検査する。
テスト中の追加pip installやネットワーク取得は不要で、社内PCの設定や利用者の起動時依存も増やさない。
PACと本体CLIを架空境界へ差し替え、専用子プロセスで実引数・環境・stdout/stderr・復元・終了を検査する。

```powershell
& .\tests\windows\launcher.Tests.ps1
if (-not $?) { throw 'Windows launcher tests failed' }
```

利用者から、HEAD `9b66e02a4ff69d17392a3fe2f4cb99f135eab351` でWindows PowerShell 5.1の
専用62テスト・Python173テストと、新wrapperのSystemモードでcheck/exportが成功したとの報告がある。
実行後のHTTPS_PROXYの存在状態・値の復元一致、CSV/JSON/metadataとGUI一覧の件数一致、
extended＋JSTのCSV列数・返却状況集計の一致も利用者報告で確認した。
これはCodex自身の接続結果や、今回の包含判定修正後HEADの実測ではない。
さらに利用者から、別名対応前のHEAD `f87e094d015b72c9385a9129abbf845db9e580bb` で
専用96テスト・Python173テスト、Systemモードのexport、プロキシ環境変数の復元、
通常のrepository外へのCSV/JSON出力が成功したとの報告がある。
これも利用者の旧HEADでの結果であり、別名対応後の実機受入完了を意味しない。
出力サンプル値のGUI照合、本物のCtrl+C、対話コンソールのgetpassは完了報告がない。
最新版は社内PCで専用テスト（8.3・シンボリックリンクの検証可否も記録）、架空ディレクトリの
別名経由の内部出力拒否、通常のrepository外への出力と環境復元を承認済み手順で再確認する。
模擬中断やfake CLIの成功を、未確認の実機項目の代わりにしない。
