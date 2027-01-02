# app-sync bundle

The sync code that Groceries and Honeydo share, as Swift packages: records and
their merge, a small server and its change feeds, the phone's sync engine, and
a harness that tests phones and server together, with the commands that build
the server for its host and check it. An app enables it with
`bin/sync --bundle app-sync`, as [bundles](../../docs/releases.md#bundles)
describe, and follows the synced
[adopter page](files/docs/app-sync/README.md). This page is for whoever changes
the packages. Sync doesn't install it.

## Decisions

The code comes from Groceries, whose
[sync design](https://github.com/jubishop/groceries/blob/main/docs/sync-design.md)
gives the reasons for its clocks, merge, feed, held pulls, and engine. What an
app defines comes from Honeydo's
[list](https://github.com/jubishop/honeydo/blob/main/docs/sync-design.md#what-the-shared-code-must-let-an-app-define).
The agent decided the rest on 2026-12-26, in
[issue #249](https://github.com/jubishop/project-starter/issues/249):

- **Four packages,** so that the server never builds GRDB and the app never
  builds the server's. Only the harness, which ships in nothing, builds both.
- **A type is a value the app defines,** not a Swift type generated or written
  for each record. Merge, storage, checks, and requests then read one
  definition, and an unknown field is a lookup that fails.
- **The app creates and migrates the phone's tables,** with the bundle's helpers.
  One migrator then orders every change to the database, and Groceries' phones,
  which had already run their migrations, keep working. `PhoneStore` checks the
  tables as it opens, so a migration that forgot something fails at once rather
  than in a sync.
- **The server stores an app with one feed as Groceries always has,** with each
  record's place in its own row, and one with a feed rule in an `entries` table.
  Groceries' production database opens unchanged, and an app with a rule pays
  for its entries alone.
- **What Groceries alone needs stays out,** such as the `member` records that
  older builds pushed. It retired them by raising its minimum build, which answers
  such a build with 426 and keeps its records and queue for the update.
- **A phone changes feeds only through a sync,** `SyncEngine.change`, since
  nothing on the phone shows that a restored server lacks what it holds.
- **A phone reconciles until a pull gives it a cursor.** The server takes a push
  without one, as on a first sync or after a restore, whatever its feed. If it
  were restored before the pull, the phone would never learn that the push was
  lost, so it pushes everything again.
- **A removal is repeated** for a phone that pushes a record its feed doesn't
  carry and has already pulled the removal, or it would keep the copy it made
  by writing.
- **An erased record stays erased,** whichever phone pushes it. A removal whose
  record isn't stored tells the server so. That takes no table of its own, and it
  covers what was erased before the server looked for it
  ([issue #295](https://github.com/jubishop/project-starter/issues/295)). So nothing
  else may leave such a removal: a push that sets no field of a new record still
  stores it, before the pusher's feed gets the removal. Beside the server, an app
  erases with a script of its own, by the adopter page's
  [statements](files/docs/app-sync/README.md#erasing-a-record), not with a command
  beside `rotate-feed`. Only Honeydo has one, and it checks in the same transaction
  what may go.
- **A photo still to upload clears its field first,** when feeds differ. The rest
  of an edit goes ahead of its photo, so the server could otherwise learn that a
  record is shared while it still holds the photo that the record had while it
  was hidden. The clear takes the clock just before the edit's, which every edit
  leaves unused. With one feed, the old photo stays until the new one is there,
  as in Groceries. A record retried because the server lost its photo takes its
  other ready writes with it, since one sent ahead could share it the same way.
- **An error is reported by its domain and code,** `Error.reportedName`, not its
  type, which every database error shares
  ([issue #266](https://github.com/jubishop/project-starter/issues/266)). It is
  public so that an app's own reports give the same error the same name.

**A field of items merges item by item,** and each item field by field, for
Honeydo's checklists. The agent decided how on 2026-12-26, in
[issue #270](https://github.com/jubishop/project-starter/issues/270):

- **It is a kind of field,** not a record for each item, since a feed's rule sees
  one record: an item couldn't tell whether its task is private.
- **On the wire** it is a field like any other, so a build that doesn't know it
  skips it. Its value is an object from each item's ID to an object of the item's
  fields, each with a value and a clock, or for a removed item, to its removal's
  clock alone. The phone's column holds the same.
- **Its own clock is that of the latest write to it,** and never earlier than one
  inside, whatever a phone sends, so whatever looks for a record's greatest clock
  need not look inside. A merge keeps the later one, even when the write changes
  nothing else, such as a removed item's text, so that all copies end up the same.
- **A removal can't be taken back,** unlike a record's `deleted`, so it can drop the
  item's fields. What it leaves stays in the record, since nothing shows that every
  phone has heard of it.
- **The limit is of the merged field,** as only the server sees what two phones
  added. A copy already past it, as after a release lowers it, still takes writes
  that add none.
- **A refusal for the limit costs only the items added.** The phone sends the rest
  again, since a check of another item, or a new title, did nothing wrong. It drops
  every item the push added, even one that would fit, so that the retry always gets
  through, whatever limit the server's release has.
- **No limit holds for a record that just left the person's feed.** The server can't
  send its copy with a refusal, and without one the phone can't tell the items it
  added from those it changed, so refusing would cost both. The next pull takes the
  record off the phone, so this can't go on.

**A phone, or the server's own code, can erase records.** The agent decided how on
2026-12-29, in
[issue #335](https://github.com/jubishop/project-starter/issues/335):

- **An erasure waits in the outbox,** in a row of its own that holds the unit in place
  of a write. So the count of edits that wait, a background push, and a change of
  person all cover it, and no app needs a migration. Until the server answers, the
  phone skips those records in what it pulls, and drops new writes to them.
- **A push carries it under a key of its own,** which a server from before reads past,
  and which a push without any leaves out. The phone goes on asking until an answer
  names the unit, so silence never passes for success. An app with one feed sends the
  same bytes as ever, and its server answers as an older one does.
- **The app decides, and by default refuses,** since only it knows what someone may
  have brought back meanwhile. The server decides only what every app needs: a phone
  can't erase what its feed doesn't carry.
- **Writes go first.** What an app lets go can hang on a write that still waits, such as
  the one that deleted the record. So the server merges a push's records before it
  erases, and leaves a unit for later when it refused a write to one of its records.
  The phone sends what is left of that write, and then the unit again.
- **The phone holds an erased record's photos until the server answers,** named in the
  unit's row, with the writes that wait to upload them. So a refusal costs nothing: a
  photo that only this phone had goes up after all, and a deleted record, whose photo a
  phone wouldn't fetch again, still has it. Meanwhile it uploads none of them, which
  would only leave the server a photo that nothing names.
- **A record added and erased in one push leaves a removal in the pusher's feed alone,**
  which stops a late copy of the push from bringing it back. Nobody else can have
  pulled it, so their feeds say nothing of it.
- **A record that the server lacks gets no removal.** After a restore, another phone may
  still hold it, and the app never said that it may go. So it can come back then, as
  whatever else was erased since the backup does.

Groceries also wrote `bin/build-server` and `bin/smoke-server`, which
[issue #252](https://github.com/jubishop/project-starter/issues/252) moved here:

- **The smoke test sends only requests,** and never opens the database, whose
  tables depend on whether the app has a feed rule. It downloads its photo only
  after a push names it, since such an app serves no other.
- **It proves that the binary runs with the app's own parts,** while the bundle's
  tests cover each route. So it syncs one record, which the app gives, and
  pushes it again to answer a held pull.
- **They build for x86-64 alone,** which the VPS that runs the apps is.
- **They write under `.build/`,** which the bundle ignores already: the release's
  files to `.build/server/`, and SwiftPM's to `.build/server-static/`.
- **The build downloads the Static Linux SDK itself,** and `swift sdk install`
  gets a file. Given a URL, the toolchain's downloader sometimes crashed on Linux
  ([issue #256](https://github.com/jubishop/project-starter/issues/256)). Given a
  file, it ignores `--checksum` without a word, so the build compares the
  checksum.
- **Both are checked files,** since an adopter's CI and `bin/check --full` pass or
  fail by them, and neither runs in production. So are `bin/check-server` and
  `bin/run-swift`.

`bin/check-server` came from Groceries' `bin/check-application`, so that Honeydo
has the same check. The agent decided how on 2026-12-30, in
[issue #344](https://github.com/jubishop/project-starter/issues/344):

- **It needs the `ios-app` bundle,** whose modules it imports from the adopter's
  `bin/`, and names that bundle where they are missing. It shares the build
  folder and pass records of `bin/check-ios`, so it has no use without it, and
  both adopters enable it. Moving those modules to the foundation was rejected,
  since adopters without an iOS app would get them, and so was a copy of them
  here.
- **It runs its steps as `bin/check-ios` does,** and holds a build slot around the
  build alone, so a wait for one uses up no time limit and the smoke test keeps
  no other build waiting.
- **A pass covers the `app-sync` settings,** not all of `.project-starter.json`,
  which every sync changes.
- **It becomes the command it is given,** since a shell script that ran it first
  and `bin/check-ios` next would leave it running when stopped.

`bin/run-swift` keeps
[a crash of Swift 6.4.4's SwiftPM on Linux](https://github.com/swiftlang/swift-build/issues/1786)
from failing CI, as it did once for Honeydo. The agent decided how on
2027-01-01, in [issue #366](https://github.com/jubishop/project-starter/issues/366):

- **It runs Swift again after that crash alone,** up to 3 times in all. Building
  with `--build-system native`, which avoids it, was rejected: Swift 6.4.4 calls
  that deprecated, and CI would build another way than the Mac does. So was
  pinning CI to 6.4.3, which has the crash's fix, since
  [toolchains stay at their latest release](../../starter/docs/foundation/engineering-policy.md#runtime-and-toolchain-versions).
- **It looks for libdispatch's `_dispatch_event_loop_drain` in the thread that
  crashed,** since the report shows every thread, and one waits for events in that
  function whatever crashed.
- **It counts a crash only before the build starts,** which a finished task's
  count shows, since SwiftPM may leave out `[Starting]`.
- **`bin/build-server` also finds the built binary through it:**
  `swift build --show-bin-path` reads other programs' output through libdispatch
  too, as `swift --version`, `swift sdk list`, and `swift sdk install` don't.
- **The release after 6.4.4 should need it no longer:** 6.4.2 and 6.4.3 had
  [libdispatch's fix](https://github.com/swiftlang/swift-corelibs-libdispatch/pull/971),
  and 6.4.4 was made without it, but the `release/6.4.x` and `release/6.5.x`
  branches had it that day. `test_run_swift.py` fails once the Swift on GitHub's
  Ubuntu image, where `bin/check` runs it, is newer than 6.4.4. If that release
  lacks the fix too, raise `FIXED_IN`. Otherwise remove the command and its test,
  have `bin/build-server`, the workflow, and `test-linux` run `swift`, and give
  Groceries and Honeydo a follow-up to do the same in `bin/check-application`.

**Never change what the packages make or send,** since phones, servers, and
shipped migrations hold it: the wire format, field and header names, the
server's tables, and the columns that each `SyncTables` helper creates. A new
need gets a new helper, whose [manual follow-up](../../docs/releases.md) says to
call it in a new migration. `MigrationTests` and `PhoneStoreTests` compare the
tables with what the first release made.

**A phone's ID** is read again in each transaction, never kept, so `PhoneStore`
can replace it as it opens a database copied from another phone. The agent
decided how on 2026-12-26, in
[issue #254](https://github.com/jubishop/project-starter/issues/254):

- **It compares `identifierForVendor`** with the one stored beside the ID.
  [Apple](https://developer.apple.com/documentation/uikit/uidevice/identifierforvendor)
  gives every device a different one, and the ID and its device change in one
  transaction. A second copy of the ID in the Keychain, under a class that never
  leaves the device, would need no column, but could fall out of step with the
  database.
- **The app passes it in,** and has to, since only the main actor can read it and
  a default would let an app leave it out unnoticed.
- **When nothing recorded the device, the phone gets a new ID,** as phones already
  in use do. Keeping theirs would leave any two that share one sharing it for
  good.
- **When iOS gives no identifier, the phone keeps its ID,** since Apple says to
  wait and ask again later. A new ID at each such launch would add up: a
  Groceries drag names the latest drag of every phone ID there was. Until a
  launch with an identifier, a copy could use the ID it shares. But the one case
  Apple names is before the first unlock after a restart, when iOS by default
  keeps the app from opening its database at all.
- **A phone restored from its own backup may keep its ID,** since iOS can give it
  the same identifier back. Its edits still take new clocks. Only a guess with
  the zero clock could clash, if the phone made one after that backup, sent it,
  and makes another for the same field before it next syncs.

## Files

| Path | Contents |
| --- | --- |
| `files/Packages/AppSync` | What both sides share. It depends on nothing. |
| `files/Packages/AppSyncServer` | The server, on Hummingbird and SQLiteNIO. |
| `files/Packages/AppSyncPhone` | The phone's store, engine, and model, on GRDB. |
| `files/Packages/AppSyncHarness` | Phones and server in one process, for an app's tests. |
| `files/bin` | The commands that build the server's static binary, smoke test it, check it on a Mac, and run Swift on Linux. |
| `files/docs/app-sync/README.md` | The adopter page. |
| `tests/` | The bundle's [tests](#tests). |

## Tests

Two made-up apps cover what an app can define: the market, whose people read one
feed, as Groceries' do, and chores, where each reads a feed of their own, as
Honeydo's do. `tests/SampleApps` defines them, and `tests/SamplePhones` makes
their tables.

- **`AppSyncServerTests`** tests the shared package and the server, on the Mac
  and on Linux.
- **`AppSyncPhoneTests`** tests the phone's package, in the Simulator.
- **`AppSyncHarnessTests`** runs two phones and the server together, on the Mac.
  `PersonalFeedTests` covers a task that stops and starts being visible to
  someone, `ChecklistTests` two people's offline edits to one checklist, and
  `ErasureTests` what a phone or the server erases, and what must stay.
- **`test_server_commands.py`** runs the two commands on stand-ins for Swift and
  for a server whose people read different feeds, `fake_server.py`, and has the
  smoke test catch each thing that server can get wrong.
- **`test_run_swift.py`** runs `bin/run-swift` on a stand-in for Swift that prints
  what a real crash did. Only on Linux does the stand-in crash, since macOS would
  write a crash report each time, and there it checks that Swift still needs the
  command.
- **`test_check_server.py`** runs `bin/check-server` in the `ios-app` tests' fixture
  adopter, with their fake Swift and Xcode.
- **`smoke-samples`** builds both apps' real servers, the programs in
  `AppSyncServerTests`, as static binaries and smoke tests them. It needs Linux,
  and off x86-64, Ubuntu's `qemu-user`, which it runs the servers under. The
  QEMU 7.0.0 that Colima 0.10.3 runs x86-64 programs with crashed about 1 start
  in 1,000 on 2026-12-28, and 31 of 720 with four at once, before a server
  logged anything. QEMU 10.2.1, which the container installed that day, crashed
  none of 3,040. Running a crashed smoke test again was rejected, since it could
  hide a server's own crash
  ([issue #300](https://github.com/jubishop/project-starter/issues/300)).
- **`test_app_sync.py`** checks that the bundle syncs into an adopter, and that
  neither side depends on what only the other needs.

[`test-swift app-sync`](../../docs/validation.md#swift-package-tests) runs the
three Swift packages, as `bin/check` does on the Mac when the bundle's Swift
changes. The [workflow](../../.github/workflows/app-sync.yml) runs
`AppSyncServerTests` and `smoke-samples` on Linux, and `tests/test-linux` does
the same in a container on the Mac.
