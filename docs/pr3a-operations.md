# PR-3a Windows実行・バックアップ・復旧手順

PR-3aはチケットIDの初回観測と未処理候補をSQLiteに記録する。Redmineへの通信はGETのみ。
日次確認では、今回の初回観測と繰越候補を分け、移動・権限変更などの可能性や保留理由を人が確認する。
初回観測だけで新規作成やフォローの要否は決めない。
以下は手動実行の手順で、[日次・週次自動実行](implementation-plan.md#e-日次週次自動実行)は未実装の候補である。
スケジュールの停止・再開は、外部で設定している場合に限る。

チケットIDを含むDB、バックアップ、端末出力は公開リポジトリとGitHubへの投稿対象から外し、
承認済みのアクセス制御と保管期間を適用する。

## 初回準備

1. Windows 11、Windows PowerShell 5.1、Python 3.12で、承認済みのリビジョンから
   `.venv` とローカルの `config.toml` を準備する。承認済みのCA bundleが必要な場合は
   `ca_bundle` を設定する。認証にはローカルファイル、環境変数、非表示プロンプトのいずれかを使う。
   [Windows 11 QUICK2確認runbook](windows-quick2-verification-runbook.md) ·
   [ローカルAPIキーファイルの運用手順](api-key-file.md)
2. VPN等が必要な場合は先に接続する。`check` でユーザーID、`resolve-project` で対象の数値IDを確認する。
   `Inherit` はRequestsの既存設定を利用する。承認済みのWindowsのシステム・プロキシを使う場合は、
   起動補助で `System` を明示する。 [Windows起動補助](windows-proxy-launcher.md)
3. リポジトリ外で、アクセスが許可されたローカル保存フォルダーを用意する。リポジトリの
   `.venv` と独立したフォルダーを使う。同期フォルダー、共有ドライブ、リンクのDBを避ける。
   SQLiteはDBの隣にジャーナルを作るため、ファイルと親フォルダーに適切な書き込み権限を設定する。

## 初回、日常、再起動後

架空の数値ID・パスを承認済みの値に置き換え、リポジトリのルートから実行する。初回だけ `init` を使う。

```powershell
$options = @{
    Command = 'detect'
    ProxyMode = 'Inherit' # VPN接続後に承認済みのSystem選択を使う場合は 'System'
    Project = '123'
    StateDb = 'C:\ApprovedData\RedmineState\観測 履歴.db'
}
& .\scripts\Invoke-RedmineReadonly.ps1 @options -Action init
if ($LASTEXITCODE -ne 0) { throw 'detect init failed' }
```

成功時は `New candidates: 0`。初回時点で見えるチケットは観測履歴に入る。空のプロジェクトでも同じ手順で作成できる。
初回作成を終えたら、日次・週次や再起動後は同じDBを使って以下を実行する。新しいPowerShellでは
リポジトリに移動し、VPN接続と `$options` の再設定を行う。

```powershell
& .\scripts\Invoke-RedmineReadonly.ps1 @options -Action scan
if ($LASTEXITCODE -ne 0) { throw 'detect scan failed' }

& .\scripts\Invoke-RedmineReadonly.ps1 @options -Action status
if ($LASTEXITCODE -ne 0) { throw 'detect status failed' }
```

直接CLIを使う場合の例。承認済みのRequestsの環境設定が適用される。

```powershell
.\.venv\Scripts\redmine-readonly.exe --config config.toml detect scan `
    --project 123 --state-db 'C:\ApprovedData\RedmineState\観測 履歴.db'
```

## 子除外DBを保全し、子を含むベースラインを作る

1. Windows 11の既存スケジュールを停止し、手動の検出も終了していることを確認する。以前と同じ引数で、
   既存の子除外DBの `status` をスイッチなしで実行する。成功日時・件数・候補をローカルに記録し、
   [バックアップ](#バックアップ)の手順で旧DBを複製する。旧DBとバックアップは元の範囲の記録として保管する。
2. VPN接続後、同じ利用者のQUICK2のGUIで指定親・子・孫以下の構成と、完了を含む全ステータスのチケット件数を確認する。
   記録した階層・件数を初回の結果と照合できるようにする。
3. リポジトリ外の承認済みローカルフォルダーで、新しい未使用パスを指定する。以下の数値ID・パスは架空例。

```powershell
$withChildren = @{
    Command = 'detect'
    ProxyMode = 'Inherit' # 承認済みのWindowsシステム経路を使う場合は 'System'
    Project = '123'
    StateDb = 'C:\ApprovedData\RedmineState\観測 履歴 子孫あり.db'
    IncludeSubprojects = $true
}
& .\scripts\Invoke-RedmineReadonly.ps1 @withChildren -Action init
if ($LASTEXITCODE -ne 0) { throw 'detect init failed' }
```

4. `Include subprojects: yes` に続くプロジェクト数（親を含む）、`Issues in last retrieval`、`New candidates: 0` を確認する。
   GUIの範囲・件数と差がある場合は運用を開始せず、階層、閲覧権限、QUICK2のフィルター動作を管理者と確認する。
5. 照合できたら、以降の実行と復元時も同じ範囲のDBとスイッチを組み合わせる。新しいPowerShellではVPN接続、
   リポジトリへの移動、`$withChildren` の設定を先に行う。日常実行の設定を更新する前に次の両方を確認する。

```powershell
& .\scripts\Invoke-RedmineReadonly.ps1 @withChildren -Action scan
if ($LASTEXITCODE -ne 0) { throw 'detect scan failed' }

& .\scripts\Invoke-RedmineReadonly.ps1 @withChildren -Action status
if ($LASTEXITCODE -ne 0) { throw 'detect status failed' }
```

直接CLIでは、3つのアクションすべてで `--include-subprojects` を指定する。子除外のv1と子を含むv2のDBは、
実行時の設定が一致する場合に使用できる。旧スケジュールを再開する場合は、旧DBと子除外の設定を使う。

## 出力と終了コード

`scan` は取得件数、新規候補の件数・ID、引き継いだ候補数、現在の未処理・保留件数と取得成功日時を表示する。
`status` は認証、プロジェクト、子を含む場合は現在の階層を照合し、候補ID、状態、最終成功時に見えていたか、
初回検出日時を表示する。チケット一覧の再取得は `scan` で行う。保留が付いた候補は、同じIDが再表示されても保留が続く。`--hold-threshold`（起動補助では
`-HoldThreshold`）は `scan` にだけ指定でき、新候補の件数がその値を超える場合に保留する。既定は20件。

`init` はDBが存在すると停止する。`scan` と `status` はDBが存在しないと停止する。新規作成と復旧の判断は
下記の手順に従う。終了コードはCLI成功が0、CLIの引数エラーや通信・状態エラーが2。起動補助の事前確認等は3、
環境復元失敗には4を返す場合がある。定期実行時も終了コードを評価し、成功後のバックアップを計画する。
非対話で運用する場合は、規則で許可された `api_key_file` を設定するか、承認された資格情報管理の
仕組みからプロセスへ `REDMINE_API_KEY` を渡す。両方が設定されていると停止する。

## 停止した場合

| 状況 | 対応 |
| --- | --- |
| 同時実行で `busy` | 実行中の処理が終わってから `status` を確認し、必要なら `scan` を再試行する。 |
| 通信、ページング、書き込み失敗 | エラーを解消し、同じDBを使う。`status` で前回成功日時と候補を確認してから再試行する。 |
| 階層ハッシュが不一致、子の追加・移動、親子関係の確認失敗 | 現在のDBを保全する。管理者と対象の階層、権限、ページ応答を確認する。変更が恒久的なら、確認済みの範囲を別の未使用DBで初期化する。 |
| 対象外の所属、プロジェクト別件数が不一致 | 状態を保全する。GUIと `subproject_id=*`、`!*` の挙動を照合し、取得中のチケット移動やフィルターの差を確認する。 |
| 前回のIDが大きく減少、またはロール変更が判明 | 定期実行を止めて現在のDBを保全する。GUIで同一ユーザー、完了を含む全ステータス、同じ子プロジェクト設定と対象件数を照合する。権限・移動・削除などを管理者と確認し、元の条件が回復した場合は再試行する。恒久変更なら別DBで再初期化する。 |
| 接続先、プロジェクト、実行ユーザーが不一致 | 設定、プロジェクトID、キーの利用主体を確認する。意図的な範囲変更には以下の再初期化手順を使う。 |
| DBが見つからない、破損または整合性エラー | スキャンを止め、現在のファイルとジャーナルを保全する。承認済みの健全なバックアップから復元する。 |
| 強制終了、再起動、異常終了 | 実行中のプロセスが存在しないことを確認し、同じDBに対して `status` を実行する。SQLiteが必要な復旧を行う。ジャーナルを手で削除しない。 |

## バックアップ

成功を確認できた時点で、スケジュールや手動実行をいったん止め、承認済みのバックアップ領域に別名で保存する。
SQLiteのバックアップAPIでコミット済み状態を複製する。実行中にDBファイルだけをコピーすると、
ジャーナルに依存する状態を正しく復元できない場合がある。
以下のパスとファイル名は架空例。

```powershell
$source = 'C:\ApprovedData\RedmineState\観測 履歴.db'
$backup = 'C:\ApprovedData\RedmineBackups\issues-2026-12-01.db'
@'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

source, backup = (Path(arg) for arg in sys.argv[1:])
uri = source.resolve(strict=True).as_uri() + "?mode=rw"
with closing(sqlite3.connect(uri, uri=True, timeout=0)) as src:
    with backup.open("xb"):
        pass
    with closing(sqlite3.connect(backup)) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise SystemExit("backup integrity check failed")
        if dst.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise SystemExit("backup foreign key check failed")
'@ | & .\.venv\Scripts\python.exe - $source $backup
if ($LASTEXITCODE -ne 0) { throw 'backup failed' }
```

バックアップ先は毎回未使用のファイル名を選ぶ。途中失敗で残ったファイルは正常なバックアップと区別して保管する。
成功後は同じ接続設定・認証・プロジェクトID・子プロジェクト設定で、バックアップ上の `status` が元の成功日時と件数を示すことを確かめる。
バックアップの定期保管、世代管理、アクセス制御は組織の規則に従う。

## 復元と、範囲変更時の再初期化

1. 検出の実行を止め、元のDBと存在する `-journal`、`-wal`、`-shm` を元の組み合わせで保全する。
   使用中のファイルを移動・上書きしない。健全と確認済みのバックアップのコピーを、承認済みの別の新規DBパスへ配置する。
2. 取得時と同じ設定・数値プロジェクトID・認証主体・子プロジェクト設定で、新しいパスに対し `status` を実行する。
   成功日時、観測件数、未処理・保留をバックアップ時の記録と照合する。照合後に `scan` を行う。
   バックアップ以降に失われた観測は復元できない。差分を確認し、その間の候補の再検出や取りこぼしを確認する。
3. 復元できる世代がない場合、または意図的に取得範囲・権限を変更する場合は、管理者と影響範囲を確認する。
   読み出せる旧DB、候補の状態、保留理由とバックアップを保管し、旧状態を参照できるようにする。
   処理途中の初回作成も同様に保全し、成功したベースラインの有無を確認する。階層変更で旧DBの `status` が停止する場合は、
   過去の確認記録と保全済みDBを保持する。
4. 新しい範囲をGUIで確認し、別の未使用パスに `init` を実行する。この操作は、その時点で取得したIDを
   ベースラインとする。旧状態の未処理候補や観測済みIDとの突合が必要な場合は、保全した記録と手動で照合する。
   DBの直接編集や強制的な上書きによる再ベースライン化は行わない。

## 実機受入の手順と検証状況

### 利用者による実機検証結果

利用者が2026年12月1日と9日に、業務用PCのWindows 11、Windows PowerShell 5.1用の起動補助、
既存のPython仮想環境、実QUICK2を使い、PR #8までマージされたリビジョン `4207af5` で検証した。

| 実施日・時点 | 検証項目 | 利用者報告 |
| --- | --- | --- |
| 2026年12月1日 | 接続と認証 | 既存の仮想環境と接続設定を再利用した。`ProxyMode Inherit` では通信がタイムアウトし、`ProxyMode System` でプロキシ経由のAPI認証に成功した。`check` と `resolve-project` が正常終了し、対象プロジェクトの数値IDを確認した。 |
| 2026年12月1日 | 初回準備と既存DBの保全 | 保存先の親フォルダーが存在せず、起動補助が停止した。HTTP 401の認証失敗時には未初期化の0バイトDBが残った。既存ファイルを上書きせずに保全し、認証を再確認して別の未使用DBパスで初期化に成功した。 |
| 2026年12月1日 | 子除外と子孫を含むベースライン | 親のみのベースラインを作成した。PR #8適用後は子除外DBを保全し、`-IncludeSubprojects` を指定して別のDBでベースラインを作成した。親子関係、チケットの所属、プロジェクト別件数の検証を経て正常終了し、初回の新規候補は0件だった。`detect status` で保存済み状態を確認し、追加チケットがない状態での `detect scan` でも新規候補は0件だった。 |
| 2026年12月9日 | PC再起動後の継続 | シャットダウンと再起動後も作業ツリーはクリーンで、検証リビジョン、仮想環境、設定ファイル、状態DBが維持されていた。API認証と対象プロジェクトの確認に成功し、同じDBの `detect status` でベースライン日時、最終成功日時、観測件数、候補状態が維持されていることを確認した。 |
| 2026年12月9日 | GUIとの照合と差分検出 | 完了を含む対象チケットのQUICK2のGUI総件数と `detect scan` の取得件数が一致した。未観測の新規チケットを検出して `pending` として保存し、保留候補は発生しなかった。`detect status` で未処理候補の保持を確認した。 |
| 2026年12月9日 | 再スキャンと候補の引き継ぎ | 再度の `detect scan` では新規候補は0件で、前回検出した未処理候補が引き継がれた。ベースライン日時は維持され、最終成功日時は更新された。 |
| 新規検出前と検出後 | SQLiteバックアップ | Python標準ライブラリのSQLiteバックアップAPIを使い、日時付きの未使用ファイル名で保存した。両方のバックアップで `PRAGMA integrity_check`、`PRAGMA foreign_key_check`、`detect status` が正常終了した。ベースライン日時、最終取得日時、観測件数、未処理・保留候補の状態がそれぞれ元のDBと一致し、検出後のバックアップにも未処理候補が保持されていた。 |
| 検証期間中 | 通信タイムアウト後の再実行 | `resolve-project` と `detect status` で一時的に通信がタイムアウトし、どちらも手動で再実行すると正常終了した。確認した範囲では観測履歴と未処理候補の消失はなかった。 |

再起動後の差分検出で確認したのは、次の成功スキャンで取得できたチケットである。
停止中に登録され、次のスキャンまでに削除・移動・非表示となって取得できなくなったチケットは検出できない。

### 自動テストで確認済み

PR #8時点の結果は、Python自動テスト352件成功、
Linux・WindowsのGitHub Actions全3ジョブ成功、Windows PowerShell 5.1起動補助テスト成功。
HTTPモックでは、子孫を含む初回取得と差分検出、対象外の所属・件数不一致・DBの範囲不一致・階層変更時の停止、
再実行時の重複防止と子除外を検証した。自動テストではSQLiteの排他制御、ロールバック、強制終了後の復旧も確認した。
[PR #8の検証記録](https://github.com/fujihara-masaki/redmine-202609/pull/8) · [GitHub Actionsの実行結果](https://github.com/fujihara-masaki/redmine-202609/actions/runs/46600414442)

### 実機で未確認・未実施

| 項目 | 残る確認 |
| --- | --- |
| 障害復旧 | バックアップを別の運用DBへ復元してスキャンを再開する試験。実機での二重起動、強制終了、DB書き込み障害の試験。 |
| 取得範囲と可視性 | 実QUICK2で階層変更時に停止すること、および権限変更・チケット移動・削除時の保留や停止。各チケットIDと所属プロジェクトのGUIとの全件照合。 |
| ネットワーク | タイムアウトの根本原因、通信経路やプロキシ設定を変更した場合の動作、異なるネットワーク環境での動作とVPN・PAC・CA設定の個別検証。自動再試行は未実装。 |
| 継続運用 | 長期運用時の取得負荷・安定性、Windowsタスクスケジューラによる定期実行、業務削減工数の測定。 |
| 利用判断 | 実機確認とは別に、正式な利用承認が必要。 |

### 実機受入の手順

1. 承認済みのテストプロジェクトで `check` と `resolve-project` を実行する。GUIで完了を含む全ステータスを対象に、
   子除外と、子・孫以下を含む場合それぞれの件数・所属を確認する。小さい `page_size` で複数ページも確認する。
2. 子除外DBを保全し、承認済みの日本語・空白を含む別パスで子を含む `init` を行う。GUIと件数を照合し、候補0件を確認する。
   二度目の `init` が停止し、`status` で初回の時刻と件数が変わっていないことを確認する。
3. 通常運用でテスト用の子プロジェクトに追加され、取得可能になった新規チケットを使う。`scan` でそのIDを検出し、
   次の `scan` と `status` で重複せず引き継がれることを確認する。
4. 検証用の別パスや認証主体、または子の設定を入れ替えた実行で、紛失相当や範囲不一致で停止することを確認する。
   テスト用コピーでバックアップ作成・復元を試し、候補・成功日時が保持されることを確認する。
5. Inheritと、承認済みのSystem経路がある場合はSystemで、VPN接続後の起動とプロキシ環境の復元を確認する。
   PC再起動後は同じDBで `status` と `scan` が継続できることを確認する。

## APIキーファイル方式での既存状態DBの継続利用

PR #10マージ後のリビジョン `8a2cf65` で、利用者がWindowsでローカルAPIキーファイル認証に切り替え、
既存の状態DBで `detect status` と `detect scan` が正常終了することを確認した。
初回ベースラインと観測履歴は維持され、未処理候補も引き継がれた。

PR #10適用後に新規チケットが増えた場合の差分検出と、PC再起動後のファイル認証は未確認。
[APIキーファイル方式の実機確認結果と未確認事項](api-key-file.md#windows実機確認結果)
