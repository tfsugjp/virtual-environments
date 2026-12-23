# ADR 0002: プラットフォーム共通のプロビジョニング信頼境界を定める

## 記録情報

- 状態: 承認済み
- 所有者: 不明
- 作成日: 2026-12-23
- 更新日: 2026-12-23
- 文書承認: 2026-12-23 の Codex 会話で Code Scanning 設計を承認
- 関連記録: `docs/adr/0001-protected-provisioning.md`、Issue #43

## 背景と要件

イメージ構築とプロビジョニングは Linux、macOS、Windows で特権インストール経路を使用します。
Code Scanning は広すぎる信頼設定、未検証の配布物とホスト鍵、資格情報の露出、
書込可能な特権経路、過剰なネットワーク設定や証明書設定を報告しました。
再実行を可能にし、無関係な設定を保持する必要があります。

## 選択肢

| 選択肢 | 要件への適合 | 利点 | 費用とリスク |
| --- | --- | --- | --- |
| 検出した経路と鍵をすべて信頼 | 低い | 設定が少ない | 書込可能な経路や傍受された鍵が信頼境界を越え得る |
| 対象ワークフローを無効化 | 低い | 一部の露出を除去 | 対応する構築と展開ができなくなる |
| 明示した入力を検証し失敗時に停止 | 高い | 信頼を限定して対応ワークフローを維持 | 信頼情報の保守と回帰検査が必要 |

## 現在の決定

### Git、SSH、パッケージ配布元

所有者と用途を確認した明示的な Git ディレクトリのみを信頼します。
SSH ホスト鍵は信頼できる指紋または承認済みの鍵情報と照合して登録します。
信頼情報がない場合や一致しない場合は停止し、鍵の更新は明示的に行います。
パッケージ署名鍵は対象リポジトリに限定し、承認済みの鍵と照合します。

### Linux の Azure エージェント

配布物を保護された領域に取得し、展開前に設定済みの SHA-256 を検証します。
サービスユーザーとして展開し、配布物を特権で実行しません。
root 管理の systemd unit でサービスを管理し、エージェントはサービスユーザーで実行します。
登録時も秘密をコマンド引数やログに含めません。
特権操作の前に経路、リンク、所有者を検証します。

### Windows と Azure

Windows の管理ディレクトリの所有者、アクセス権、再解析ポイントを検証します。
WinRM は信頼できる証明書と接続先の識別情報の一致を必須にします。
Azure イメージ構築は接続前に信頼できる証明書を設定できる場合のみ許可し、
設定がない場合や無効な場合は停止します。
証明書の秘密情報や他の秘密をコマンド引数やログに含めません。

Azure 仮想マシンは既定でパブリック IP を持たずに作成します。
公開を明示的に指定した場合は、先にネットワークのセキュリティ規則を設定します。
公開アドレスの関連付けには送信元範囲と許可ポートの明示を必須にします。

### IIS Express

証明書の鍵強度、用途、ローカルのバインドとの互換性を検証します。
対応する強い鍵設定と TLS に必要な用途を使用します。
無効な証明書を拒否し、無関係なバインドを保持します。

## 影響と見直し条件

運用者は外部サービスの信頼情報を提供し、保守する必要があります。
必要な信頼情報、証明書、ネットワーク制限がない場合はプロビジョニングを停止します。
配布元の署名鍵、サービスのプロトコル、プラットフォーム要件が変わった場合に見直します。
自動テストでは拒否時の動作と安全な設定での再実行を確認します。
必要な環境がない場合はプラットフォームやクラウドの検証範囲を記録します。

## 参照資料

| ID | 資料 | URL | 確認日 | 関連箇所 |
| --- | --- | --- | --- | --- |
| S1 | Git configuration | <https://git-scm.com/docs/git-config> | 2026-12-23 | `safe.directory` |
| S2 | GitHub SSH key fingerprints | <https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints> | 2026-12-23 | 公開ホスト鍵 |
| S3 | Ansible unarchive | <https://docs.ansible.com/ansible/latest/collections/ansible/builtin/unarchive_module.html> | 2026-12-23 | 配布物の展開 |
| S4 | Packer Azure builder | <https://developer.hashicorp.com/packer/integrations/hashicorp/azure/latest/components/builder/arm> | 2026-12-23 | 接続前の設定 |
| S5 | WinRM configuration | <https://learn.microsoft.com/en-us/windows/win32/winrm/installation-and-configuration-for-windows-remote-management> | 2026-12-23 | リモート管理設定 |
| S6 | Azure network security groups | <https://learn.microsoft.com/en-us/azure/virtual-network/network-security-groups-overview> | 2026-12-23 | ネットワーク規則 |

## 変更履歴

| 日付 | 以前の決定 | 新しい決定 | 理由 | 資料 | 承認 |
| --- | --- | --- | --- | --- | --- |
| 2026-12-23 | 初版 | 明示的な共通信頼境界 | #43 の Code Scanning 指摘 | S1–S6 | Codex 会話で承認 |
