# Release contract and recovery

`.github/workflows/release.yml` starts on pushes to the canonical repository’s
`main`. Read-only admission checks the GitHub protection flag, repository and
workflow identity, immutable push before/after SHAs, and one matching closed,
merged PR from GitHub's REST API. Checkout and every writer use the push after
SHA. A later main tip does not change the queued source. Compiler and
nonpublishing validation jobs have read-only contents permissions and no publishing
secrets. Action SHAs are pinned; the supported release path fixes native hosted
labels. Both release and intentional validation use the [same staged candidate
workflow](STAGED-BUILD.md), whose hosted acceptance remains NOT_RUN.

Release runs are serialized with `queue: max`, retaining up to 100 pending runs
instead of replacing a previous pending merge. GitHub's queue limit still applies;
cancelled runs can be retried for the same eligible merge. The pinned actionlint
does not yet understand `queue` or `cache-mode`; independent workflow validators
check queue/cancellation policy, literal cache access, reusable caller caps and
duplicate keys, suppressing only those unsupported-key diagnostics. All other actionlint checks remain enabled.

リリースは`queue: max`で直列実行し、GitHubの上限である100件まで待機できます。
待機中のマージを次のマージで置き換えません。取り消された実行は同じ適格マージで再実行します。
固定版actionlintが未対応の`queue`と`cache-mode`は別途検証し、他のlint検証は維持します。

The workflow resolves the commit/version and both runners once, reserves an
unpublished draft, builds native ISO/QCOW2/VMDK/source candidates, stages complete
per-architecture sets, validates the aggregate, uploads its Actions artifact, and
only then promotes the draft. A missing/failed/skipped required stage blocks the
publication transition. `producer.actions.promote` requires the uploaded
artifact ID/digest, current run ID, exact version/source/attempt-derived name and
non-expired metadata. The Actions run and uploaded artifact head SHA must match the exact merged
build source, alongside clean checkout identity and full remote validation.

[v2026.03.8](https://github.com/michibiki-io/shirube-os/releases/tag/v2026.03.8)
was published on 2026-11-12. The latest retained native cohorts
have corresponding-source restoration, component clearance and guest-lifecycle
receipts; exact candidate results and remaining failures are recorded in
[PR #2](https://github.com/michibiki-io/shirube-os/pull/2). Historical component
reports are scoped to their recorded inputs, not a reason to repeat completed
checks. Neither those receipts nor `license-audit.json` alone replace the final
aggregate validator. Failed or missing required evidence still blocks publication.

For unpublished validation, retained binaries and sources keep their original
source commit and signing cohort. A later verifier-only change is recorded as a
separate runtime-verifier/review head; it never relabels the retained source set
as a new build. Production publication still requires the exact eligible merged
commit and the complete coherent candidate contract below.

`Test` runs only on pull-request `opened`, `synchronize`, `reopened` and
`ready_for_review` events; new PR commits use `synchronize`. Direct main/other
branch pushes, tags, closed PRs, manual dispatch and `merge_group` do not start
Test. Job/check names and runners are unchanged. Release admission validates the exact merged source before granting writer access. Test success does not establish
image acceptance. The native trial remains explicitly dispatched on feature
branches with its existing cache behavior.

The existing eligible, non-no-op merged Release automatically attempts to populate
shared main caches: public compiler layers and unsigned `native`, `vpp`, `kea`,
`salt` and `runtime` payloads. No separate full-build priming run is required.
Release defaults to GitHub `cache-mode: read`; its gated build caller explicitly
uses literal `write`. The six cache jobs inherit that effective mode and caller
cap. Admission and all other staged jobs explicitly use `read`. Inline admission
independently gates every compiler export and stage save after checking the
original repository, protected main ref, exact workflow identity and push
before/after SHAs, and the PR number admitted by the release caller. The after
SHA equals `github.sha`, including while queued.
PR validation, fork-repository dispatch and feature dispatch use a read caller.
Optional exact-main manual validation uses a separate, mutually exclusive write
caller only in `michibiki-io/shirube-os`; its resolver checks source equals
`github.sha` before repository Python. See [cache contracts](STAGED-BUILD.md#automatic-main-cache-population-and-optional-validation).

GitHub keyword `cache-mode` (`read`/`write`) controls service access, separately
from `inputs.cache-mode` (`cold`/`warm`), which selects intentional prior-cache use.
Stage saves require success and no exact outer hit; optional compiler export uses
`ignore-error=true`. Buildx keeps `cache-binary: false` to prevent implicit binary
post-saves. Cache-v2 keys and inner inventory/integrity/provenance checks remain
unchanged. Kernel signing secrets/state, clearance and guest
success remain fresh and outside shared caches. Actual runner saves and the next
warm hit remain **NOT_RUN**; fixtures and optional exports prove neither.
Hosted acceptance of the new Release/validation caller configuration is also
**NOT_RUN**: Test does not execute those workflows. On the first ordinary
post-merge Release, inspect workflow startup and the expected write-capable
cache-mode warning before treating its cache logs as evidence.

Approval to merge into main authorizes executing the merged build recipes with
cache credentials. Those recipes and **all shared-main cache writers** must be
trusted. Hashes preserve integrity/provenance; they cannot protect against a
malicious trusted writer. Cache eviction may still require fresh compilation.

Existing compiler artifacts remain bound to the original source commit and run.
Same-run recovery revalidates those bindings; it cannot establish acceptance of
a new commit. Rerunning an old run uses its old workflow/code and does not apply
this fix. Do not relabel or substitute artifacts across runs.

The active [main ruleset](https://github.com/michibiki-io/shirube-os/rules/26762240)
requires PRs and restricts its bypass to PRs. The release workflow checks
`GITHUB_REF_PROTECTED` at runtime. The flag reports protection, while the PR-only
settings are an operational prerequisite. GitHub can mark a PR indirectly
merged when direct writes are allowed. Reassess release admission before
permitting direct writes to main. The public Actions event policy is unchanged.

`Test`はPRの`opened`、`synchronize`、`reopened`、`ready_for_review`だけで起動します。
PRへの追加commitは`synchronize`で検証します。mainや他ブランチへの直接push、タグ、
PRのclose、手動実行、`merge_group`では起動しません。ジョブ名とrunnerは維持します。
リリースの読み取り専用ジョブは、書き込み権限を持つジョブを起動する前に、正確なマージ済みソースを検証します。
Testの成功だけではイメージの合格を意味しません。native trialはfeature branchでの
明示的な手動実行と既存のキャッシュ動作を維持します。

既存のReleaseは、適格かつno-opでないマージ後の実行で、公開コンパイラーと
署名前の`native`、`vpp`、`kea`、`salt`、`runtime`をmainの共有キャッシュに自動保存します。
別の全工程ビルドによる初期化は不要です。
ReleaseのGitHub `cache-mode`は既定で`read`とし、既存ゲートを通るbuild呼び出しだけを
リテラルの`write`にします。保存する6ジョブは呼び出し元の実効モードと上限を継承し、
admissionと他のステージジョブは明示的に`read`を指定します。
inline admission は正規リポジトリ、保護された main、ワークフローの出所、push 前後の SHA、
検証済みの PR 番号を確認して export と save を制御します。待機中も push 後の SHA と `github.sha` は一致します。
PR、forkリポジトリ、feature dispatchはreadで呼び出します。
任意の手動検証は元リポジトリのmain dispatchだけを排他的なwrite経路にし、
リポジトリのPython実行前にsourceと`github.sha`の一致を確認します。

GitHubの`cache-mode`（read/write）はサービス側のアクセス制御で、
既存キャッシュを使うか選ぶ`inputs.cache-mode`（cold/warm）とは別です。
ステージは成功し、正確な外側キーのヒットがない場合だけ保存します。
コンパイラーのexportは`ignore-error=true`による任意の試行です。
Buildxの`cache-binary: false`、cache-v2のキー、内容と来歴の検証は維持します。
kernelの署名用秘密鍵と状態、clearance、guest成功結果は共有キャッシュに入れず、毎回検証します。
実runnerでの保存成功と次回のwarm hitは**NOT_RUN**で、fixtureや任意のexportでは実証できません。
新しいRelease・検証caller構成のGitHub上での受理も**NOT_RUN**です。Testはそれらを実行しません。
最初の通常のマージ後Releaseでworkflowの起動と、write指定に伴う警告を確認してから、
キャッシュログを保存の証拠として扱います。

mainへのマージ承認は、キャッシュ認証情報を持つビルドレシピの実行許可になります。
承認済みレシピと、mainの共有キャッシュに書き込むすべてのwriterを信頼する必要があります。
ハッシュは整合性と来歴を検証しますが、悪意ある信頼済みwriterからは保護できません。
キャッシュの削除や欠落によって再コンパイルが必要になる場合もあります。

既存のコンパイラー成果物は元のソースcommitとrunに結び付いたままです。
同じrunの復旧でもこの対応を再検証し、新しいcommitの合格根拠にはできません。
古いrunの再実行は古いworkflowとコードを使うため、この修正は適用されません。
別runの成果物への付け替えや、ラベルを変更した流用はしません。

正規リポジトリの [main ruleset](https://github.com/michibiki-io/shirube-os/rules/26762240)
は PR を必須とし、ルールのバイパスも PR に限定しています。実行時には
`GITHUB_REF_PROTECTED` を確認します。PR 必須の設定は運用上の前提です。
直接 push を許可すると、GitHub が関連 PR を間接的にマージ済みと扱う場合があります。
main への直接 push を許可する前に、リリースの事前判定を見直してください。

## Merged-change impact

English

Publication and validation are independent decisions in `producer/release_plan.py`
(policy schema 2). The publication values are `publish`, `none`, and `hold`;
validation is `focused` or `candidate`. Classification uses semantic consumer roles,
not PR titles, labels, or whether a compiler edit might produce identical bytes.
A build improvement may change bytes while remaining validation-only.

| Semantic change | Publication | Required verification |
| --- | --- | --- |
| Product behavior/configuration, pinned sources, patches, legal material | publish | Both native architectures, current candidate, aggregate and all existing publication gates |
| Compiler/toolchain/build/package/cache infrastructure | none | Current dual-architecture candidate and aggregate remain required; known build-only merges automatically run focused checks and explicitly defer these gates |
| Publication/orchestration control | none | Focused orchestration/contract tests; candidate/guest skipped-not-required |
| CI-only workflow checks | none | Focused checks and ordinary unfiltered PR CI |
| Explanatory docs and root unittest modules/helpers | none | Ordinary PR CI; no new guest PASS |
| Artifact/source/security/guest acceptance contracts, schemas, fixtures/evidence | none unless product also changes | Current candidate and aggregate under the changed contract |
| Known product mixed with infrastructure | publish | Union of required gates |
| Unknown role, including either rename side or a deleted path | hold | Conservative current candidate and aggregate; no version reservation |
| Invalid inventory/untrusted event | blocked/rejected | No allocation or build |
| Failure/cancellation | no publication | Required failed/unrun remains visible; no cleanup of a product reservation |

Product paths include `guest/`, `patches/`, `third_party/`, `LICENSES/`, source and
package-selection locks, product branding/configuration generators and the native
image definition. Build roles include compiler/native/stage/component recipe
families, containers, build scripts, artifact workflows and context controls.
Publication controllers (`actions.py`, `release_plan.py`, and the release workflow)
are focused control inputs. Root `tests/test_*.py` and `tests/*_fixture.py` are
unittest families; explanatory `README.md`/`docs/**/*.md` are docs families.
`tests/fixtures/`, `docs/evidence/`, schemas and examples are acceptance inputs,
never suffix-exempt. Explicit compile declaration consumers override docs/test
families. New unknown producer modules/root files hold rather than mint a version.
The exact role table and ordered matching rules are executable in the policy.

Extension contract: identify the installed product, build, validation or control
consumer first; update the semantic role/dependency declaration and add positive,
negative and consumer-mutation regressions. A new executable consumer of a doc or
fixture must declare that input. Inspect Docker copies, compile input declarations,
imports, shell/workflow consumers and the source/security contract. Do not add an
issue-number exemption or silently treat unfamiliar input as harmless. Product
roles precede consumer overrides; consumed docs/tests precede their ordinary roles.
Changing classification alone is control work, not a product-release request.

The resolver checks every page of the PR file inventory, including both sides
of renames and all deletions. Original PR messages and dependency blob evidence
use the push before SHA as their base. The push after SHA binds the exact
checkout and the release candidate.

The highest-version published stable release supplies the cumulative baseline.
An exact already-published source verifies its own assets. Otherwise the
baseline must be an ancestor of the target, and a stale or divergent target
stops before reservation or draft mutation. An admitted merge with pending
known product changes runs all product gates. An unknown role anywhere in the
interval holds publication and preserves the triggering PR's validation scope.
With no pending product changes, the triggering PR's scope still applies and
no version, tag or draft is allocated. Release mutations independently
recompute the same authorization and check the exact reserved version and
source, including on failed-job reruns. Notes include cumulative history and
original current-PR messages absent after squash or rebase.

Candidate-only runs display fixed `v<stream>.0` for attribution. The run,
commit and attempt distinguish those artifacts from a public version.
Read-only candidate jobs use the same staged workflow and same-run immutable
compiler/architecture artifacts. Both candidates are downloaded and individually
validated, then the existing shared-provenance/combined manifest/checksum/full
validator runs locally. No release staging, asset upload or promotion occurs.
Every mutation entry rechecks the event, complete inventory, cumulative product
classification and exact source; a candidate version string is not authority.

Only the original product `build` caller retains the write cache cap and release
purpose. Validation-only uses `read` and `purpose: validation`; inline admission
withholds cache-writer status. Existing main dispatch behavior is unchanged.
Kernel writer admission independently recognizes product `build`, merged-main
`candidate-validation`, manual `validate-main`, manual seed and automatic seed
provenance. PR/fork/feature validation remains read-only. See [seed operation and trust](STAGED-BUILD.md#dedicated-kernel-seed-operation). Content scopes, artifact digests,
architecture/source identity, fresh kernel keys/signing, source clearance and
current guest checks are unchanged. No signed kernel or old guest PASS is reused.
Changed compiler or acceptance dependencies justify a current candidate; unchanged
control/docs/test changes keep focused scope when no product change is pending. Prior
published evidence proves only its recorded source/version/bytes/contracts.
Compile caches can assist work only through their existing trust/content gates;
a hit never proves binary equality or guest acceptance.

`release-plan-<attempt>` records source/run/attempt, policy SHA-256, roles, Git
before/after blob+mode identities, required scopes, invalidation/non-reuse reasons
and required-but-unrun or required-but-deferred gates before candidate execution. `release-evidence-<attempt>`
and the final job summary record `passed`, `failed`, `required-but-unrun`,
`required-but-deferred`, or `skipped-not-required`. A skipped publish cannot hide a required validation failure.
If cancellation prevents the final job from running, the initial plan remains
unrun evidence and the Actions cancellation is authoritative; it is never PASS.
A product candidate reserves its owned draft before compilation and publishes only
after both architectures, aggregate, remote assets and verified Actions upload.
Failure/cancellation retains that draft; later product allocation skips reserved
versions. Candidate-only failure leaves Actions evidence without a reservation.
Existing .12, empty .13 draft and cancelled run 43462814939 are not modified.

The commit-wide `git archive` includes docs and tests in corresponding sources.
On the first repair merge, confirm the push run starts and the plan for its
exact SHA includes the outstanding product changes from #57. Verify both
candidate sets, aggregate validation, the Actions artifact and the published
tag after the ordinary release completes. If admission fails because GitHub's
merge metadata has not settled, rerun the failed jobs in that run to fetch it
again for the same source. If a commit message or a platform
condition skipped the push workflow, the next eligible main merge includes
those pending changes. The blocked #28 run retains its original workflow.

日本語

**公開判定**（publish/none/hold）と**検証 scope**（focused/candidate）を別々に決めます。
製品の動作、設定、固定 source、patch、法的入力は製品公開の対象です。
compiler、toolchain、build、cache の変更は、バイナリが変わる可能性があっても検証専用です。
公開制御と CI の変更には限定した契約試験を要求し、文書と単体試験だけの変更には通常の PR CI を行います。
受入契約、fixture、schema、証拠資料は候補検証の対象で、文書や test の拡張子だけでは除外しません。
未知、削除、rename 両側を分類し、未知が製品と混ざる場合も公開を保留します。

分類の拡張では、製品、build、受入、制御の消費先を調べ、意味上の規則と依存宣言を更新します。
肯定例、反例、消費先追加の mutation test を追加します。
新しい test や説明文書を1件ずつ除外リストへ登録する必要はありません。
実行入力として宣言された文書や試験ファイルは、通常の文書や単体試験より優先して候補検証の対象にします。
分類規則だけの変更では製品公開を行いません。

PR の変更一覧を全ページ取得し、件数、一意性、状態、改名の両側、削除を検証します。
元のコミットメッセージと依存ファイルの比較には push 前の SHA を使い、配布物は push 後の SHA に結び付けます。
版番号が最大の公開済み安定版を基準に累積変更を分類します。同一ソースを公開済みの場合は資産を検証して終了します。
基準が対象の祖先でなければ、版の予約やドラフト資産の変更前に停止します。
未公開の製品変更には通常の公開ゲートを適用します。未分類の変更があれば公開を保留し、起動元 PR の検証範囲を維持します。
未公開の製品変更がなければ、版、タグ、ドラフトを割り当てません。
公開処理は失敗ジョブの再実行時も、元の push と累積判定から認可を再計算し、版とソースの予約を照合します。
検証専用候補は帰属表示に固定の `.0` を使い、ソース、実行、試行で公開物と区別します。
同一 run の両 architecture の候補を個別検証してからローカルで集約し、既存の provenance、manifest、checksum、両 architecture の validator を通します。
Release への staging、upload、promotion は行いません。
公開関数もイベントと累積の製品判定、正確な source を再確認します。

検証専用 caller の component cache 権限は read のままです。
kernel writer は独立し、明示的な build、candidate-validation、validate-main、manual-seed、automatic-seed を検証します。
PR/fork/feature は読取専用で、miss しても privileged main 作業は起動しません。
従来の製品 build と main dispatch の信頼境界を保持します。
compiler 入力や受入契約の変更には現行候補を要求し、新規署名と現行 guest 検証を維持します。
制御、文書、単体試験だけの変更では高価な kernel/guest 作業を行いません。
cache hit や過去版の PASS を現行成果物の同一性や合格として扱いません。

plan artifact は実行前の required-but-unrun と source/run/attempt、policy hash、変更前後の Git object/mode、分類と無効化理由を記録します。
最終 evidence と job summary は passed、failed、required-but-unrun、required-but-deferred、skipped-not-required を区別します。
publish が skip しても、必須の候補検証が失敗した run は成功になりません。
取消により最終記録が走らない場合も、初期 plan は未実施の証拠として残り、取消を PASS としません。
製品候補の失敗や取消では所有 draft を保持し、検証専用では予約自体を作りません。
既存の公開済み .12、空の .13 draft、取消済み run は変更しません。

文書と試験は `project-source.tar` の対応ソースに含まれます。
修正マージ後は push で起動することと、その SHA の計画に #57 の製品変更が含まれることを確認します。
通常のリリースが完了したら、両方の候補、集約検証、Actions の成果物、公開タグを確認します。
GitHub のマージ情報の反映待ちで事前判定が失敗した場合は、その実行の失敗ジョブを再実行し、同じソースの情報を取得し直します。
コミットメッセージなどで push の実行が省略された場合は、次の適格な main マージで未公開変更を回収します。
失敗した #28 を再実行しても、その実行には当時のワークフローが使われます。

### Automatic execution and pending full validation

Required validation and automatic execution are separate. A complete known merge
inventory with **build present**, triggering publication `none`, and roles confined to
build/control/ci/test/docs runs focused checks automatically. It does not start a
full candidate or product build. Relevant changes may ensure missing kernel
seed coverage after acquiring the shared producer queue (see the seed operation). Shared workflow/launcher changes keep their
conservative candidate/aggregate requirement; this policy does not classify them
as kernel-only. Control/test/docs-only behavior remains focused with full gates
skipped-not-required. Product, acceptance, unknown and mixed inventories retain
their existing conservative automatic scope. Rename origins, deletions and every
paginated file participate; malformed/incomplete inventories reject classification.

A cumulative publication hold preserves those automatic scopes and deferrals.
Without a required failure, the final status prioritizes pending required
validation, then publication held, then optional seed pending. The hold reason
and `kernel_seed_status` stay visible separately.

After focused success, intentionally unrun candidate/aggregate gates remain
`required-but-deferred`; evidence status is `pending-required-validation`, distinct
from `passed-required-scope`. `result.json`, the step summary and a warning
annotation prominently show PENDING. This intentional deferral alone completes
the planning/evidence workflow without failure. An actually performed required
failure/cancellation, missing/failed focused checks, or any other missing required
work or an attempted seed-chain failure still fails. Deferred means neither passed nor failed. Cache discovery is bounded. A safe cold compile is the fallback when no trusted artifact is available.

| Evidence | Meaning |
| --- | --- |
| Focused passed | Lightweight checks succeeded for that exact merge; full pending remains |
| Seed scope passed | Every selected kernel seed chain succeeded; full/aggregate/ISO/guest/Release NOT_RUN |
| Full candidate and aggregate passed | Independent same-source full validation evidence; publication still separately guarded |
| Required-but-deferred | Intentionally unrun; pending, never full acceptance |
| Required-but-unrun | Missing required work outside intentional deferral; failure |
| Skipped-not-required | Policy does not require this gate |
| Failed/cancelled | Required performed work did not succeed; never masked by deferral |

To request full validation later, explicitly dispatch `validate-staged.yml` with
`source-ref` set to the exact desired source, a stream-compatible version and an
intentional cold/warm mode. Main dispatch requires source == workflow SHA; for an
older source use the supported feature workflow ref and resolved exact commit.
Record source/run/attempt, both architecture candidates and actual guest/gate
results. Leave absent aggregate evidence unrun; a manual run name cannot supply it.
The seed dispatch is separate and does not satisfy these full gates.

Deferred records are immutable per-run evidence. Later manual full validation
creates independent evidence for its exact source; it never rewrites or clears
old pending records. There is no cross-run ledger, backfill or daemon. The next
product candidate builds and freshly validates **its exact merged source**, which
includes every intervening unvalidated infrastructure change. Published-to-current
history remains cumulative. Old guest, seed or manual evidence cannot substitute
for that fresh validation. Publication independently requires product admission,
both fresh architecture candidates, aggregate, stage and verified upload gates.

### 日本語: 自動実行と full 検証の延期

必要な検証と自動実行を分離します。
起動元の完全な変更一覧に build が含まれ、公開判定が none で、役割が build/control/ci/test/docs に限られる場合は focused だけを自動実行します。
full candidate と製品 build は起動しません。
関連する変更では、共通 producer queue 取得後に不足する kernel seed だけ補充できます。
共有 workflow や launcher の変更に対する candidate/aggregate の必要性は残り、kernel-only とは分類しません。
control/test/docs だけなら従来どおり focused と skipped-not-required です。
product、acceptance、unknown、混在は既存の保守的な自動実行を維持します。
rename の両側、削除、全 page の変更を含め、不完全や不正な一覧は拒否します。

累積変更で公開を保留した場合も、起動元の検証範囲と延期を維持します。
必須の失敗がない実行では、最終状態で必須検証の保留、公開保留、任意の seed 保留の順に優先します。
公開保留の理由と `kernel_seed_status` はそれぞれ記録します。

focused 成功後、意図して未実行の candidate/aggregate を required-but-deferred と記録します。
status は pending-required-validation で、passed-required-scope と区別します。
result.json、step summary、warning annotation の3点に PENDING を表示します。
この延期だけなら planning/evidence workflow は失敗せず完了します。
実行した必須検証の失敗や取消、focused の未実施や失敗、それ以外の必須検証の欠落は失敗にします。
延期は合格でも失敗でもありません。
この green planning run も Release 成功 run の最新10件の探索窓を消費します。
古い seed が窓外になる場合は、安全な通常コンパイルへ戻します。

focused 成功はその merge の軽量検査、seed 成功は選択した全 kernel chain の seed 生成だけを示します。
full candidate と aggregate の成功は exact source の独立した検証です。
required-but-deferred は未実施で pending、required-but-unrun は延期対象外の欠落で失敗、skipped-not-required は policy 上不要です。
必須検証の failure/cancellation と実行した seed の失敗は延期で隠しません。
seed 成功では full/ISO/guest/Release の NOT_RUN や既存 pending は解消しません。

後で full 検証する場合、validate-staged.yml に exact source-ref、Stream 互換 version、cold/warm を指定して手動実行します。
main dispatch は source と workflow SHA の一致が必要です。
古い source は既存の feature workflow ref から exact commit に解決します。
source/run/attempt と両 architecture、実際の guest と gate の結果を記録します。
aggregate の証跡がなければ未実施のまま残し、手動 run の名前から合格を推定しません。
seed dispatch は別操作です。

延期記録は run ごとに不変です。
後の手動 full 検証は、その exact source の独立証跡になり、過去の pending を書き換えたり消し込んだりしません。
横断台帳、backfill、daemon は作りません。
次の product 候補は、その間の未検証基盤変更をすべて含む現行 merged source を全体として新規検証します。
公開後から現行までの累積履歴も維持します。
過去の guest/seed/manual 成功で代替せず、公開は製品 admission、両候補、aggregate、stage、検証済み upload の gate を独立に要求します。
実 seed 生成、hosted 取得と hit、storage peak、full-kernel 高速化は実測まで NOT_RUN です。

| Revised Issue #40 AC | Implementation and focused evidence / 実装と限定した証拠 |
| --- | --- |
| AC1 | Inline admission and `ConsumerTests` / `AdmissionAndQueueTests`: entrypoints, cold/warm, fork heads and independent kernel writer |
| AC2 | `kernel_seed` source key, `IndexTests`, `InputAndDecisionTests`, actual compiler result and key-rotation fixtures |
| AC3 | `PRODUCER_KINDS`, `verify_producer`, index/export ownership, ZIP and attempt adversarial tests |
| AC4 | Post-queue planner, missing/covered/unknown/superseded/expiry/manual decisions; no full-build fallback chain |
| AC5 | Shared top-level queue, isolated PR/feature groups, validated selected matrix, existing complete seed recipe |
| AC6 | `release_plan`, `EvidenceTests`, history/classification/deferred execution tests; future product validation remains fresh |
| AC7 | Focused compiler/signing/provenance/workflow fixtures and validators; exact-head Test CI and independent PR review are separate evidence, heavy workflows NOT_RUN |
| AC8 | This policy and bilingual seed operation, bounds, queue/attempt/partial-failure costs and bootstrap explanation |

## Version allocation

Release versions follow `v<Stream YYYY.MM>.<Shirube revision>`. With pinned
Stream `2026.03`, the first release is `v2026.03.0`; each new eligible merged
commit on that baseline advances the revision (`v2026.03.1`, `v2026.03.2`, ...).
Updating the pinned baseline to `2026.04` starts `v2026.04.0`. A baseline downgrade
is rejected. The month keeps its leading zero; this is a Stream-aligned version
scheme, not strict SemVer. Tags, release titles, ISO/disk/source names, Shirube integration-package
versions, manifests and OS version output use the same resolved value. Third-party
component versions remain at their exact pinned upstream values.

After selecting the actual release version, `resolve` runs a local, network-free
integration approval preflight for both amd64 and arm64 before emitting the
resolved commit/version. Runner matrices and stage deadlines are defined in the
workflows; resolve emits no runner matrix. Fresh releases run it before creating
their draft; unfinished-draft retries check their reserved version again. Failure stops resolution without
starting builds or creating a new draft. Published releases keep their existing
complete-asset verification and no-op path. Eligibility, reservation ownership,
supersession and publication gates remain in force. The preflight uses shared
integration identity/notice inputs and the bounded same-Stream revision policy
in [LICENSES.md](LICENSES.md); its retained-notice input does not verify freshly
downloaded bytes or replace final source, dependency, guest or publication checks.

`resolve` は実際のリリース版を決定後、commitとversionを出力する前に amd64 と arm64 の
integration 承認をローカルで確認します。ネットワークは使用しません。
runnerの行列と各ステージの制限時間はworkflowで定義し、resolveは行列を出力しません。
新規版は draft 作成前、未完了 draft の再試行は予約済みの実版で確認し、
失敗時はビルド開始と新規 draft 作成を防ぎます。
公開済みリリースでは従来どおり全成果物を検証し、再ビルドせず終了します。
適格性、予約の所有権、後続版による失効、公開の条件は維持します。
識別情報と通知文の入力を共用し、[LICENSES.md](LICENSES.md) の同一 Stream 内に限る
方針を適用します。保持通知を使う事前確認は、新たな取得物の内容や最終ソース検証、
依存の確認、guest 試験、公開時の検証を代替しません。

Unpublished drafts reserve their version even if their build or validation fails.
A later eligible commit skips versions reserved by other commits and receives the
next revision. Rerunning the same commit keeps its own reserved version unless
a higher normal (non-prerelease) version has already been published: `resolve`
rejects that superseded unpublished draft rather than publishing an older version
after its successor. `publish` checks again before changing aggregate assets, and
`promote` checks both before validation and immediately before publication. These
checks also cover **Re-run failed jobs**, which can reuse a successful `resolve`
job's old outputs without running that job again. The evidence job downloads the
plan artifact named by those resolve outputs, not the current attempt number.
Its result records `plan_run_attempt` and `evidence_run_attempt` separately.
部分再実行でも resolve 出力が指す元の plan を読み、plan の生成 attempt と
evidence の生成 attempt を別々に記録します。
This does not change verification-only reruns of an already published release.
Only published releases establish the release ancestry check. Draft reservations
affect version allocation and baseline-downgrade checks; they do not establish
ancestry or waive any publication gate.

A draft reserved on a newer Stream baseline also blocks allocation after a
return to an older baseline, even while that draft remains unpublished. This is
intentional fail-closed behavior. Recovery requires a person to verify that the
reservation is still unpublished and not in use by another run before deciding
whether to discard it. Published releases and their assets remain immutable;
this recovery does not permit deleting or changing a published release.

Conventional Commit subjects/bodies and SHAs form release notes, including
breaking-change notices. Their type does not change Stream's year/month. PR
titles do not determine versions or substitute for individual commits. GitHub
commit metadata is checked for complete coverage. The exact eligible merged
commit/version is resolved once and shared by both architectures; permitted
reruns keep the reserved version, subject to the superseded-draft rejection above
and the published-asset verification rules below.

`producer.release.validate` validates the metadata contract against actual files:
identity, complete architecture/role sets, physical sizes, hashes, checksum
coverage, candidate generations, required check outcomes, detailed evidence and
exact source/license members. Every required result must be `PASS`; `SKIP`,
`NOT_RUN`, missing checks and inconsistent evidence fail. This validator does not
execute a VM: it consumes evidence from a trusted producer. Synthetic validator
fixtures are explicitly marked and are not runtime acceptance evidence.

Candidate generations bind each architecture's ISO/disks/source/evidence to the
same build-internal signing keys. Before publication, reuse only a complete
verified candidate; otherwise rebuild the whole architecture candidate and
regenerate aggregate metadata in unpublished staging. Never mix generations.

Publish only after every required gate passes and the entire asset set exists in
an unpublished draft. Every source component archive must be below the GitHub
2 GiB per-asset limit. Hash every asset plus `manifest.json` in `SHA256SUMS`;
checksums do not include themselves. Verify all source archives and their member
hashes. Retain source archives with the binaries in the same release.

GitHub permits at most 1000 assets per release, including the manifest and
checksum list ([release quotas](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)).
Debian source components are grouped into plain-tar parts of at most 16
components, with a conservative 1 GiB input budget per part. Their original
source archives, copyright files and recipes remain byte-identical under separate
component directories. The inventory gives each exact part/member/hash reference;
the normal source restoration command handles these parts directly. Custom
component archives retain their existing format. Each new part is independently
re-read before original intermediate component archives are removed. Aggregate
validation counts the manifest/checksum assets, and draft staging rejects an
over-limit set before deleting or uploading any candidate material.

GitHub Releaseはmanifestとchecksumを含めて最大1000アセットです。
Debianソースは最大16コンポーネントごとの非圧縮tarにまとめ、各partの入力を
余裕を持って1 GiB以内に制限します。原本アーカイブ、著作権表示、ビルド手順の
内容を変更せず、別々のディレクトリーへ収録します。inventoryにpart名、member名、
ハッシュを記録し、通常のソース復元コマンドで復元できます。新しいpartの全memberを
再検証してから中間アーカイブを削除します。合計数が上限を超える場合、候補の削除や
アップロードを始める前に停止します。

After publication, reruns must download and verify the complete recorded set,
including metadata, before doing any build work. An exact match is a verification-
only no-op. Missing or changed published material fails without any upload,
replacement, metadata rewrite or repair. Recover with a new eligible merged
change and superseding version. Reconcile uncertain publication outcomes against
live release state before retrying. Draft staging and final promotion are implemented in `producer.actions`.
They recheck draft ownership before writes and reconcile uncertain final
publication against live release state without rewriting a published set.

OCI status is independently `NOT_RUN`. The current validator refuses a positive
OCI claim because live-evidence validation is not implemented. Local QEMU boot
success cannot establish live OCI compatibility.

The skill-based release baseline was rendered and inspected before adaptation.
This OS producer intentionally does not publish builder containers to a registry,
use QEMU for cross-architecture compilation, or require Helm/cloud deployment.
Relevant merged PRs are selected by actual changed paths rather than PR-title
formatting. `scripts/release/compute_release.py` and
`scripts/release/generate_release_notes.py` expose the same canonical policy for
local inspection.

Release manifests and per-architecture evidence bind the explicitly selected
`qemu_accelerator` (`kvm` or validated `tcg`). A missing or differing value fails
validation. Architecture-specific virtualization/runtime/resource variables are
documented in [BUILD.md](BUILD.md); resource or virtualization failure does not
choose another runner or publish a partial result. Policy accepts explicit TCG
for both architectures, and the release workflow defaults to TCG for both hosted
runner classes. This is not runtime acceptance: historical ARM64 TCG component
passes and the retained ARM64 native-KVM candidate are distinct evidence.
Complete hosted-candidate resource/time and runtime acceptance remain separately
gated; see [BUILD.md](BUILD.md#explicit-release-virtualization-and-container-runtime)
and [retained candidate evidence](VALIDATION.md#retained-candidate-evidence-2026-11-11).

manifestと検証記録の仮想化方式も照合します。不足・不一致は公開を拒否し、資源や
仮想化の不足を別runnerへの自動切替で隠しません。policyは両アーキテクチャの明示的な
TCGを受け付け、hosted runnerの既定値もTCGです。ただし設定の受入れは実行試験の
合格ではありません。過去のARM64 TCGコンポーネント試験と、保持候補のnative KVM
試験は区別し、hosted候補全体の容量・時間・ランタイムの合格は別途必要です。

## Fixed unsigned artifact migration window

Normal trusted warm Release misses may use the fixed successful unsigned stages
from run `43164071342` until `2026-11-19T05:50:46Z`. The build caller alone adds
`actions: read`, inherited only by the five importing jobs; PR/manual callers
retain contents-only permissions. Full bounds, provenance, failure behavior and
NOT_RUN hosted evidence are in the [fallback contract](STAGED-BUILD.md#bounded-original-release-artifact-fallback).
No source Release operation or separate full build is part of this migration.

通常の信頼済みwarm Releaseのmissでは、`2026-11-19T05:50:46Z`まで固定runの成功した署名前stageを取り込めます。
build callerにだけ`actions: read`を追加し、対象5jobが継承します。
PRと手動callerの権限は広げません。
制限、来歴、失敗時の動作、NOT_RUNの実環境証拠は上記contractを参照してください。
元Releaseの操作や別の全工程ビルドは行いません。

## Completed v2026.03.8 recovery (Issues #24 and #26)

English

[v2026.03.8](https://github.com/michibiki-io/shirube-os/releases/tag/v2026.03.8)
was published at `2026-11-12T13:48:33Z` (`draft=false`, `prerelease=false`).
[Recovery run 43229875239](https://github.com/michibiki-io/shirube-os/actions/runs/43229875239)
passed in 6m 1s. Original source/tag
`4498c6104b65dfae37be1e5ebe8d78c27100884b` remained distinct from controller
`937431ecac06efcc8198535a1dbc008f8f08808c`.

The original run was `43164071342`, attempt `1`, artifact `13941132568`.
Its GitHub upload digest was
`783c13ef2ef1a80c42ec66c561fe2c59bdc014cec1296031213d53731d34d0e2`;
this is upload evidence, not a fresh ZIP-byte hash.
The 182 existing assets totaling 19,162,268,023 bytes were downloaded once and
validated with the original source's validator, without rebuilding or re-uploading.
The published bytes remained unchanged. Metadata SHA256 values were:

- `manifest.json`: `326b10ea6b13bcf83d4a9f6845cdc7b8505b6584881dc0d2cb2b60dcdb438745`
- `SHA256SUMS`: `11d0bb47006a6ff6a7f6ffcff49319dd4c89941ece35560765bcf7548d26e874`

Issue #26 retires the one-time workflow, module and dedicated tests; their
implementation remains in Git history. Normal artifact/run/source binding,
ownership/inventory checks and promotion regressions remain in place.
Historically, Issue #26 used five exact publication exclusions. The semantic
policy above now classifies those controller/test/deletion paths before release
lookup or allocation, while also verifying checkout identity. The three
retired entries (`.github/workflows/recover-release.yml`,
`producer/recover_release.py`, `tests/test_recover_release.py`) remain because
removed files are included in the deletion PR's complete changed-file inventory.
Together with `producer/actions.py` and `tests/test_actions.py`, these exact
exemptions keep that PR non-image after merge. Both rename origins and destinations are classified; unknown roles hold
publication and require candidate validation, while known mixed product changes publish.
This completion does not change unrelated historical hosted, OCI or cache evidence.

日本語

[v2026.03.8](https://github.com/michibiki-io/shirube-os/releases/tag/v2026.03.8)は
`2026-11-12T13:48:33Z`に公開済みです（`draft=false`、`prerelease=false`）。
[復旧run 43229875239](https://github.com/michibiki-io/shirube-os/actions/runs/43229875239)は6分1秒で成功しました。
元ソースとtagは`4498c6104b65dfae37be1e5ebe8d78c27100884b`、
controllerは`937431ecac06efcc8198535a1dbc008f8f08808c`で、両者は別々のcommitのままです。

元runは`43164071342`のattempt `1`、artifactは`13941132568`です。
GitHub upload digestは
`783c13ef2ef1a80c42ec66c561fe2c59bdc014cec1296031213d53731d34d0e2`です。
これはuploadの証拠であり、新たにZIPのbytesを取得してhashしたという記録ではありません。
既存の182 assets（合計19,162,268,023 bytes）を一度だけ取得し、元ソースの検証器で検証しました。
再ビルドや再uploadはなく、公開したbytesも変更していません。
metadataのSHA256は次のとおりです。

- `manifest.json`: `326b10ea6b13bcf83d4a9f6845cdc7b8505b6584881dc0d2cb2b60dcdb438745`
- `SHA256SUMS`: `11d0bb47006a6ff6a7f6ffcff49319dd4c89941ece35560765bcf7548d26e874`

Issue #26で一回限りのworkflow、module、専用テストを削除し、実装はGit履歴に残します。
通常公開のartifact、run、sourceの対応検証、所有権と一覧の検証、公開処理の回帰テストは保持します。
Issue #26 当時の5つの完全一致除外は、現在は上記の意味上の制御、試験、削除の分類で扱います。
checkout identity は非公開経路でも確認し、Release 参照と割当前に分類します。
削除した3パス（`.github/workflows/recover-release.yml`、`producer/recover_release.py`、
`tests/test_recover_release.py`）も削除PRの全変更一覧に含まれるため、除外に残します。
`producer/actions.py`、`tests/test_actions.py`と合わせて、削除PRをmerge後もイメージ対象外に保ちます。
rename元とrename先の両方を判定し、未知は公開を保留して候補検証を要求します。
既知の製品入力との混合変更は製品公開の対象です。
今回の完了によって、無関係な過去のhosted、OCI、cacheの検証記録は変わりません。

## Completed v2026.03.14 recovery (Issues #46, #48 and #50)

[Shirube OS v2026.03.14](https://github.com/michibiki-io/shirube-os/releases/tag/v2026.03.14)
was published on 2026-11-20 at 04:39 UTC as release 448240202 from product
source `0a1eeb67a9e6f56b59c601ca9db06c59f0c80c9b`. The earlier
[recovery attempt](https://github.com/michibiki-io/shirube-os/actions/runs/44652548222)
timed out waiting for an upload response. [Recovery run 44672002992](https://github.com/michibiki-io/shirube-os/actions/runs/44672002992)
completed staging, independent remote validation, Actions upload and publication
without rebuilding. Its distinct controller commit was
`748533d4b5af798a10a7ef6dc6c5bd41bccc713c`.

The release contains 182 assets: 90 for each architecture plus `manifest.json`
and `SHA256SUMS`. At retirement, the two metadata files matched the API
SHA-256 values, and all 180 payload names, sizes and digests matched the
published inventory. The payloads were not downloaded again for this retirement.
[Actions artifact 14601997719](https://github.com/michibiki-io/shirube-os/actions/runs/44672002992/artifacts/14601997719)
has GitHub-reported upload SHA-256
`a77d302ecd3759db77082de29076ab7f9632c74f3916ab6e696ec9259414805a`; the
archive was not downloaded for this check and follows normal retention.

The one-time entry point, controller and dedicated tests are retired from main
and remain in Git history. Keep the workflow and controller's exact control-path
entries; the dedicated test path is covered by the general test rule. These
deletions appear in this change inventory and in later cumulative release
classification. Nothing here changes the normal Release path or removes the
published assets, tag, Actions artifact, or historical runs.

### 日本語

v2026.03.14 は 2026年11月20日 13:39 JST に公開されました。初回の復旧は
upload 応答待ちで中断しましたが、run 44672002992 は再ビルドせず、staging、
公開先からの再取得・検証、Actions artifact の作成、正式公開まで完了しました。
製品ソースと復旧を実行したコードのコミットは上記のとおり別です。

公開済み182件のうち、manifest と checksum は実ファイルの SHA-256 を照合し、
残る180件は名前・サイズ・digest を公開 API と照合しました。撤去時に180件を
再取得してはいません。復旧専用の入口だけを撤去し、通常の公開処理や公開済み
成果物・tag・run 履歴は変更しません。削除パスも今回と今後の累積リリース判定に
含まれるため、workflow と復旧用コードの完全一致の control 分類は残します。
専用テストは共通の test 分類で扱います。
## NetBird 0.85.2 and December Bookworm maintenance

- Shirube OS installs the official NetBird 0.85.2 headless Linux clients for
  amd64 and arm64. The matching Go 1.26.10 SDK is retained for corresponding-source
  reconstruction. The test fixture uses the matching NetBird 0.85.2 server.
- Linux 6.6.166 uses the authenticated kernel.org archive and the retained
  Stream recipes. The timewait lookup patch retains the acquire ordering with
  the stable kernel's updated namespace lifetime checks. The native module ABI
  is `6.6.166-vyos`.
- Debian and Debian Security are pinned to `20261219T000000Z`.
  The native Dropbear build takes the Debian Security source
  `2022.83-1+deb12u4` and retains the authenticated Stream PAM patch. The
  installed Dropbear must link PAM and the system libtomcrypt from
  `1.18.2-6+deb12u1` or later.
- The Bookworm IPsec daemon and its libraries use strongSwan
  `5.9.8-5+deb12u7` or later. The separate Stream Python VICI package remains
  the client for the management socket. Sites that depend on peer-supplied
  CRLs or hash-and-URL certificate retrieval should review
  `charon.accept_crls` and `charon.hash_and_url.allowed_urls`. Upgrade peers in
  an existing strongSwan HA cluster together because the sync protocol version
  changes. [Debian advisory DLA-4992-1](https://security-tracker.debian.org/tracker/DLA-4992-1).

## One-time v2026.03.16 recovery

The normal [release attempt](https://github.com/michibiki-io/shirube-os/actions/runs/50698212848/job/156550216527)
validated the assembled draft, then stopped during the Actions upload. The
temporary workflow restores publication from release ID 490532649 and product
commit `8f601c57239e4f3bb0d250b0cc3a4085d80cafab` using the existing files.

After the PR checks and review pass, use **Create a merge commit** and put
`[skip ci]` in the final merge commit message on main. Leave the PR head
commits free of the directive so PR checks run. The pending product changes
would otherwise trigger a competing automatic release. Verify no competing
release is running or queued, then select **Recover v2026.03.16 publication**
from Actions and run it on main. The directive does not affect manual dispatch.
[GitHub workflow skip directives](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/skip-workflow-runs)

The recovery validates every downloaded asset with the pinned product
validator, uploads a fresh Actions artifact, and publishes the same draft.
The release notes record the source, controller, upload and digest. Confirm the
workflow's publication readback, exact source tag and linked artifact before
retiring the temporary entry point. If verification or upload fails while
the release is still a draft, dispatch again after resolving the failure. If
the publication response is uncertain, check the release and tag first.
After verification, use a normal PR and merge message without the skip
directive to remove the temporary workflow, producer module and dedicated tests.
Remove the recovery-only workflow head argument from the artifact validator
if it has no other callers, and retain the verified recovery run and artifact
in the release history.

### 日本語

元の実行では組み立て済みドラフトの検証が成功し、Actions へのアップロード中に停止しました。
一時ワークフローは、既存のリリース ID 490532649 と製品コミット `8f601c5` に固定して公開を再開します。

PR のチェックとレビューが完了したら、**Create a merge commit** を選び、main に作成する最終マージコミットの
メッセージにだけ `[skip ci]` を入れます。これにより未公開の製品変更を取り込む通常リリースと復旧の競合を防ぎます。
通常リリースが実行中・待機中でないことを確認し、Actions の **Recover v2026.03.16 publication** を main で手動実行します。

復旧実行は製品コミットの検証器で全資産を照合し、新しい Actions 成果物をアップロードして同じドラフトを公開します。
公開後の照合、製品コミットを指すタグ、リリース本文の成果物リンクと SHA-256 を確認してから一時ワークフローを撤去します。
公開前の検証やアップロードで失敗した場合は、ドラフトが残っていることを確認してから再実行します。
公開結果が不明な場合は、先にリリースとタグを確認します。
確認後は通常の PR で復旧ワークフロー、コントローラー、専用テストを削除します。
撤去時のマージメッセージにはスキップ指示を入れません。成果物検証器の復旧用引数は
他の呼び出し元がなければ削除し、確認済みの復旧実行と成果物はリリース履歴に記録します。
