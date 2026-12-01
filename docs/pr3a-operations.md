# PR-3a Windows実行・バックアップ・復旧手順

PR-3aはチケットIDの初回観測と未処理候補をSQLiteに記録する。Redmineへの通信はGETのみ。
チケットIDを含むDB、バックアップ、端末出力は公開リポジトリとGitHubへの投稿対象から外し、
承認済みのアクセス制御と保管期間を適用する。

## 初回準備

1. Windows 11、Windows PowerShell 5.1、Python 3.12で、承認済みのリビジョンから
   `.venv` とローカルの `config.toml` を準備する。APIキーは非表示プロンプトから入力する。
   承認済みのCA bundleが必要な場合は `ca_bundle` を設定する。セットアップは既存の手順に従う。
   [Windows 11 QUICK2確認runbook](windows-quick2-verification-runbook.md)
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
非対話で運用する場合は、承認された資格情報管理の仕組みからプロセスへ `REDMINE_API_KEY` を渡す。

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
   ベースラインとする。旧状態の未処理候補や観測済みIDとの突合が必要な場合は、次工程へ引き継ぐ。
   DBの直接編集や強制的な上書きによる再ベースライン化は行わない。

## 実機受入の手順と検証状況

- **子除外の実機報告**　Windows 11・QUICK2で初回ベースライン作成に成功し、取得件数は0件だった。
- **自動テスト済み**　HTTPモックで、子・孫を含む初回と差分、対象外所属、階層変更、件数の不一致、DBの範囲不一致、
  再実行時の重複防止、既存の排他・異常終了復旧と子除外を検証した。
- **子を含む実機未確認**　Windows 11・Windows PowerShell 5.1の起動補助、実QUICK2の `/projects.json` と親IDの可視性、
  `subproject_id=*` と `!*` のGUI照合、VPN・PAC・プロキシ・CA、取得負荷と復旧。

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
