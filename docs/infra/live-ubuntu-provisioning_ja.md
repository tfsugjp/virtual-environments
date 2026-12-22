# インフラ運用ガイド　稼働中の Ubuntu ホストへの展開

## 記録情報

- 所有者　不明
- 最終更新　2026-12-22
- 状態　承認済み
- 文書承認　2026-12-21 の Codex 会話で承認された Issue #22 の計画
- 関連 ADR　[保護されたプロビジョニング](../adr/0001-protected-provisioning_ja.md)

## 対象とインベントリ

既存の Ubuntu 24.04 または 26.04 x86-64 ランナーホストで使用します。各プレイブックは対応する `ubuntu2404_builders` または `ubuntu2604_builders` グループを対象とし、Ubuntu の共有ロールを使用します。コントローラーに非公開のインベントリを用意し、各版でホストの別名を一つ指定します。

`live_host_provisioning=true` はイメージ用のクリーンアップを省き、他サービスのログと一時ファイルを保持します。再起動は再起動要求マーカーがある場合に行います。この指定がないイメージ構築では従来のクリーンアップと再起動を行います。

## 前提条件と権限

コントローラーにはリポジトリ、必要なコレクション、対象ホストへの SSH 接続と sudo 権限が必要です。`INVENTORY` に承認済みインベントリの絶対パス、`HOST_2404` と `HOST_2604` にそれぞれ一つのホスト別名を設定します。認証情報とホストアドレスは非公開のインベントリか秘密情報の保管先で管理します。

各ホストの OS 版、空き容量、サービス状態、実行中のランナージョブの有無を確認します。ホスト構成と無関係なデータはサイトの復旧手順に従って扱います。対象ランナーの稼働状態と有効化状態を記録します。再起動後も起動しないよう対象ユニットを無効化し、`KillMode=process` を確認して、ジョブ終了後に停止します。リスナー停止後もワーカーを再確認し、残っているジョブの終了を待ってからファイルを削除します。

保護検査が安全でないパスを検出した場合は、信頼できる基準から対象を限定して復元します。基準や復旧方法を確認できない場合は作業を停止します。

公式 Ubuntu の root 所有ディレクトリが 0775 または 0777 の場合、live モードとともに `repair_protected_directory_modes=true` を指定できます。対象は `/opt`、`/usr/share`、`/usr/local/bin` のみで、0755 に戻す前の権限を `/var/lib/protected-directory-repair` に記録します。配下の内容は変更せず、既存のツリー検査を継続します。

Miniconda の初期構築を復旧するときは、`/opt/runner-provisioning/.miniconda-state` に記録された root 専用隔離領域にパッケージキャッシュを保持します。
実行環境は保護ツリー検査に合格する必要があります。既存キャッシュは記録した識別情報の明示承認後にのみ採用します。
検証に失敗した場合は識別情報が一致するときにキャッシュを復元し、処理記録を保持します。
隔離内容は実行も削除もしません。

全体の再構築が明示的に承認された場合、`images/ubuntu/scripts/helpers/reset-managed-provisioning.py` の `--path` で管理対象の 6 パスをすべて検査してから削除します。
リセットの承認後、各パスに `--remove --path PATH --confirm RESET-MANAGED-PROVISIONING` を指定し、信頼できる配布元から再構築します。
対象は `/opt/hostedtoolcache`、`/opt/actionarchivecache`、`/imagegeneration`、`/usr/local/.ghcup`、`/usr/local/share/vcpkg`、`/usr/local/lib/android` です。
既存ツールの内容はバックアップしません。
`/usr/local/bin` の無関係な項目は保持します。

## 事前確認と展開

以下はコントローラーのリポジトリルートから実行します。PowerShell の例にはコントローラー上の PowerShell 7 と Ansible が必要です。事前確認で構文を検査し、対象ホストを表示します。各一覧に意図した 1 台だけが表示されることを確認してから展開します。

両プレイブックを事前確認します。

```bash
(
  set -eu
  if [ -z "$INVENTORY" ] || [ -z "$HOST_2404" ] || [ -z "$HOST_2604" ]; then
    echo "Set INVENTORY, HOST_2404 and HOST_2604 first." >&2
    exit 1
  fi
  cd ansible/ubuntu2404
  ansible-playbook -i "$INVENTORY" playbooks/ubuntu2404.yml --limit "$HOST_2404" -e 'live_host_provisioning=true repair_protected_directory_modes=true' --syntax-check
  ansible-playbook -i "$INVENTORY" playbooks/ubuntu2404.yml --limit "$HOST_2404" -e 'live_host_provisioning=true repair_protected_directory_modes=true' --list-hosts
  cd ../ubuntu2604
  ansible-playbook -i "$INVENTORY" playbooks/ubuntu2604.yml --limit "$HOST_2604" -e 'live_host_provisioning=true repair_protected_directory_modes=true' --syntax-check
  ansible-playbook -i "$INVENTORY" playbooks/ubuntu2604.yml --limit "$HOST_2604" -e 'live_host_provisioning=true repair_protected_directory_modes=true' --list-hosts
)
```

```powershell
if (-not $env:INVENTORY -or -not $env:HOST_2404 -or -not $env:HOST_2604) {
    throw 'Set INVENTORY, HOST_2404 and HOST_2604 first.'
}
$targets = @(
    @{ Directory = 'ansible/ubuntu2404'; Playbook = 'playbooks/ubuntu2404.yml'; HostAlias = $env:HOST_2404 }
    @{ Directory = 'ansible/ubuntu2604'; Playbook = 'playbooks/ubuntu2604.yml'; HostAlias = $env:HOST_2604 }
)
foreach ($target in $targets) {
    Push-Location $target.Directory
    try {
        ansible-playbook -i $env:INVENTORY $target.Playbook --limit $target.HostAlias -e 'live_host_provisioning=true repair_protected_directory_modes=true' --syntax-check
        if ($LASTEXITCODE -ne 0) { throw 'Syntax check failed.' }
        ansible-playbook -i $env:INVENTORY $target.Playbook --limit $target.HostAlias -e 'live_host_provisioning=true repair_protected_directory_modes=true' --list-hosts
        if ($LASTEXITCODE -ne 0) { throw 'Host listing failed.' }
    } finally {
        Pop-Location
    }
}
```

保守条件を確認した後、24.04 のホストだけに展開します。

```bash
(
  set -eu
  if [ -z "$INVENTORY" ] || [ -z "$HOST_2404" ]; then
    echo "Set INVENTORY and HOST_2404 first." >&2
    exit 1
  fi
  cd ansible/ubuntu2404
  ansible-playbook -i "$INVENTORY" playbooks/ubuntu2404.yml --limit "$HOST_2404" -e 'live_host_provisioning=true repair_protected_directory_modes=true'
)
```

```powershell
if (-not $env:INVENTORY -or -not $env:HOST_2404) {
    throw 'Set INVENTORY and HOST_2404 first.'
}
Push-Location ansible/ubuntu2404
try {
    ansible-playbook -i $env:INVENTORY playbooks/ubuntu2404.yml --limit $env:HOST_2404 -e 'live_host_provisioning=true repair_protected_directory_modes=true'
    if ($LASTEXITCODE -ne 0) { throw 'Provisioning failed. Review the host before proceeding.' }
} finally {
    Pop-Location
}
```

初回の展開結果を確認し、同じホストに再展開して検証します。成功後に記録したサービス状態へ戻し、26.04 のホストへ進みます。

```bash
(
  set -eu
  if [ -z "$INVENTORY" ] || [ -z "$HOST_2604" ]; then
    echo "Set INVENTORY and HOST_2604 first." >&2
    exit 1
  fi
  cd ansible/ubuntu2604
  ansible-playbook -i "$INVENTORY" playbooks/ubuntu2604.yml --limit "$HOST_2604" -e 'live_host_provisioning=true repair_protected_directory_modes=true'
)
```

```powershell
if (-not $env:INVENTORY -or -not $env:HOST_2604) {
    throw 'Set INVENTORY and HOST_2604 first.'
}
Push-Location ansible/ubuntu2604
try {
    ansible-playbook -i $env:INVENTORY playbooks/ubuntu2604.yml --limit $env:HOST_2604 -e 'live_host_provisioning=true repair_protected_directory_modes=true'
    if ($LASTEXITCODE -ne 0) { throw 'Provisioning failed. Review the host before proceeding.' }
} finally {
    Pop-Location
}
```

プレイブックはランナーのジョブ待ちやツール内容のバックアップを自動で行いません。1 台ずつ作業してください。live モードは `/run/reboot-required` が存在する場合に再起動します。`live_host_defer_reboot=true` を併用する場合、保守コントローラーが必要な再起動と再接続の確認を行います。再起動は Docker、PHP などのサービスを一時停止します。稼働中ホスト向けの設定は `NEEDRESTART_MODE=l` で再起動対象の一覧を出しますが、パッケージの保守スクリプトがサービスを再起動する場合があります。24.04 の PowerShell 7.7 から 7.6 への変更は、APT の事前検査で他パッケージの変更や削除がない場合に限り許可します。保守時間を確保してください。

## 運用と検証

Ansible の結果、PowerShell の版、ソフトウェア報告書、検証結果を確認します。再起動後は接続と元のサービス状態への復帰を確認し、アプリケーションとランナーの接続を検証します。初回結果を確認してから同じホストに再展開し、報告書とサービス状態を再確認します。

展開したコミットとホストごとの結果を記録します。ここに示した手順例の実行結果は本書では確認していません。

## 復旧と後片付け

再構築に失敗した場合は次のホストへ進まず、対象ランナーを停止・無効化したまま、非公開の保守記録とログを保持します。原因を修正して再構築を再開します。破壊的なリセットを繰り返す場合は明示的な承認が必要です。再展開の検証成功後に記録したランナー状態へ戻します。パッケージ変更では、サイトの復旧手順によるホスト全体の復元が必要になる場合があります。今回作成した一時インベントリと成果物だけを保管方針に従って整理します。

## 情報源

| ID | 文書 | URL | 確認日 | 内容 | 用途 |
| ---- | ------ | ----- | -------- | ------ | ------ |
| S1 | ansible-playbook | <https://docs.ansible.com/projects/ansible/latest/cli/ansible-playbook.html> | 2026-12-21 | 構文検査とホスト一覧 | 対象の事前確認 |
| S2 | ansible.builtin.reboot | <https://docs.ansible.com/projects/ansible/latest/collections/ansible/builtin/reboot_module.html> | 2026-12-21 | 再起動と再接続の検査 | ホストの復旧確認 |
| S3 | needrestart changes in Ubuntu 24.04 | <https://discourse.ubuntu.com/t/needrestart-changes-in-ubuntu-24-04-service-restarts/44671> | 2026-12-21 | パッケージが独自にサービスを再起動する可能性 | 停止影響の計画 |

## 変更履歴

| 日付 | 変更前 | 変更後 | 理由 | 情報源 | 承認 |
| ------ | -------- | -------- | ------ | -------- | ------ |
| 2026-12-21 | 初版 | 稼働中ホスト向け運用ガイド | 展開時の既存サービスとデータの保護 | S1, S2, S3 | Issue #22 の承認済み計画 |
| 2026-12-21 | 手動復元のみ | 限定的な権限修復を追加 | 既存ホストの 0777 対応 | Issue #22 | Codex 会話で承認 |
| 2026-12-21 | 限定的な権限修復 | 承認済みの管理対象再構築 | 既存ツールを退避せず再構築し、無関係な項目を保持するため | Issue #22 | Codex 会話 |
| 2026-12-22 | 保護ツリーの復旧 | Miniconda キャッシュ隔離 | 分割パッケージのキャッシュを検証中も保持するため | ADR 0001 | Codex 会話で承認 |
