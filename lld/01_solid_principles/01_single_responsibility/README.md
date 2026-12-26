# Single Responsibility Principle (SRP)

## 1. In one minute
Robert C. Martin (*Clean Architecture*, 2017) defines SRP as: **a module should be responsible to one, and only one, actor** (commonly stated as "one reason to change"). SRP does **not** mean "a class should only have one method"—it means unrelated concerns driven by different teams or policies (such as password cryptography, SQL storage, and email templates) should live in separate classes so changing one cannot accidentally break the others.

---

## 2. How it works
Compare [bad_example.py](./bad_example.py) with [good_example.py](./good_example.py):
- **Violation (`bad_example.py`)**: `UserManager` mixes user data, password hashing, raw SQL formatting (even introducing SQL injection!), and SMTP dispatch. A change in email templates or hashing algorithm forces edits to the same class that owns database writes.
- **Refactored (`good_example.py`)**: Responsibilities are split along actor boundaries and composed via `Protocol`s:
  - `User`: immutable domain entity (hides `password_hash` from `repr`).
  - `PBKDF2PasswordHasher`: salted password hashing and constant-time verification (`hmac.compare_digest`).
  - `InMemoryUserRepository`: thread-safe persistence and atomic case-insensitive username uniqueness.
  - `RecordingEmailNotifier`: welcome email transport.
  - `RegistrationService`: thin workflow coordinator that validates input, hashes outside locks, persists atomically, and triggers notification.

```mermaid
flowchart LR
    Reg[RegistrationService] --> Hash[PasswordHasher]
    Reg --> Repo[UserRepository]
    Reg --> Mail[EmailNotifier]
    Repo --> User["User (frozen entity)"]
```

Run both examples:
```bash
python3 lld/01_solid_principles/01_single_responsibility/bad_example.py
python3 lld/01_solid_principles/01_single_responsibility/good_example.py
```

---

## 3. Use cases
1. **User registration and authentication services**: Security owns password hashing (`Argon2id`/`scrypt`/`PBKDF2`), Data/Infra owns database persistence, and Product/Marketing owns welcome emails. Separating them lets Security upgrade the hash cost factor without touching SQL or email code.
2. **Order checkout and invoicing**: Separating `Order` (domain invariants), `TaxCalculator` (finance/compliance rules), `OrderRepository` (persistence), and `InvoiceRenderer` (PDF/HTML formatting) keeps tax law changes isolated from database migrations.
3. **ML data pipelines**: Splitting `DataLoader` (I/O), `FeatureTransformer` (domain math), `ModelTrainer` (optimization), and `MetricsReporter` (logging) allows each piece to be tested with fast local fakes and reused between offline training and online serving.

---

## 4. When not to use it
- **Over-fragmenting a cohesive class into single-method "nano-classes"**: Splitting `Order.add_item()` and `Order.remove_item()` into `OrderItemAdder` and `OrderItemRemover` destroys cohesion—both methods operate on the exact same invariant (`Order`'s line items) for the same actor.
- **Tiny throwaway scripts or prototypes**: Creating 5 files and 4 Protocols for a 40-line one-off migration script adds indirection without reducing risk.
- **Splitting tightly coupled state**: If two classes must constantly reach into each other's internals to stay consistent, they likely belong together as one cohesive module.

---

## 5. Trade-offs

| Dimension | SRP-Aligned Decomposition | Monolithic "God Class" | Over-Fragmented Nano-Classes |
| :--- | :--- | :--- | :--- |
| Blast radius of a change | Isolated to one component | High — editing email can break DB writes | Low per file, but simple changes touch 6 files |
| Unit testability | Easy — inject fast fakes per collaborator | Hard — requires mocking DB + SMTP together | Easy per class, heavy wiring boilerplate |
| Code navigation | Clear roles along team/domain seams | Everything in one huge file (hard to read) | "Ravioli code" — jumping across dozens of tiny wrappers |
| Merge conflicts across teams | Low — teams own separate classes | Frequent conflicts in one hot file | Low |

---

## 6. What goes wrong
1. **Confusing "one responsibility" with "one method"**: Creating anemic classes that only hold fields while scattering invariants across `UserValidator`, `UserUpdater`, `UserGetter` makes the codebase harder to reason about than a single cohesive entity.
   - *Fix*: Group methods that share the **same invariants and change for the same actor/stakeholder** inside one cohesive class.
2. **Putting check-then-save uniqueness in the coordinator instead of the repository**: Doing `if repo.find(u): raise` then `repo.save(u)` in `RegistrationService` creates a Time-Of-Check-to-Time-Of-Use (TOCTOU) race where two concurrent signups both pass `find()` and overwrite each other.
   - *Fix*: Enforce uniqueness atomically inside the persistence layer (`save_unique` under a lock in memory, or a `UNIQUE` index in SQL).
3. **Using plain unsalted SHA-256 for passwords**: Fast general-purpose hashes allow offline brute force and identical hashes for two users with the same password.
   - *Fix*: Use a slow, salted password KDF (`Argon2id`, `scrypt`, `bcrypt`, or stdlib `hashlib.pbkdf2_hmac` with a per-user random salt from `secrets.token_bytes`) and compare with `hmac.compare_digest`.
4. **Holding DB locks while running CPU-heavy hashing or external SMTP calls**: Running PBKDF2 or SMTP inside `InMemoryUserRepository._lock` stalls all concurrent registrations.
   - *Fix*: Hash passwords *before* acquiring the repository lock and send emails *after* releasing it.

---

## 7. Interview questions

1. **What does "one reason to change" actually mean in SRP? Does it mean one method per class?**
   - *Answer*: No. In *Clean Architecture*, Robert C. Martin clarifies that a "reason to change" corresponds to a **single actor** (a stakeholder group or policy owner). A `UserRepository` can have `save`, `find_by_username`, and `delete`—multiple methods, all serving the single persistence responsibility. Mixing SQL and SMTP in `UserManager` violates SRP because DB schema changes and email template changes come from different actors and change on different schedules.
   - *Follow-up*: How do you spot an SRP violation during code review? Look for classes whose imports span unrelated domains (`sqlite3`, `smtplib`, `hashlib`, `jinja2`), huge constructors with 8+ dependencies, or tests that need unrelated mocks just to test one calculation.

2. **In `RegistrationService`, what happens if `repo.save_unique()` succeeds and `notifier.send_welcome()` fails because SMTP is down?**
   - *Answer*: The user is safely persisted (not lost), and `ConnectionError` propagates so the caller knows the welcome email failed—without leaving locks held. In production, you avoid coupling user creation to SMTP uptime by writing a `user.registered` event into a **transactional outbox** in the same DB transaction and delivering the welcome email asynchronously with retries.
   - *Follow-up*: Should you delete the user from the DB if the welcome email fails? Usually no—creating the account is the primary business transaction, while the welcome email is a retryable side effect.

3. **Why did we refactor `find_by_username()` + `save()` into a single atomic `save_unique()`?**
   - *Answer*: Checking existence in `RegistrationService` and saving in a separate call creates a race condition (TOCTOU): two concurrent requests for `"contested_user"` both see `None`, both hash, and the second silently overwrites the first. Moving uniqueness enforcement into `save_unique()` (a lock in memory, or a `UNIQUE` constraint on `LOWER(username)` in Postgres) guarantees exactly one request wins.
   - *Follow-up*: Why hash the password *before* calling `save_unique()`? Password KDFs (PBKDF2/scrypt/Argon2) are intentionally slow (tens to hundreds of milliseconds); running them outside the lock/transaction avoids holding locks across expensive CPU work.

4. **How do SRP and Cohesion relate to each other?**
   - *Answer*: They are two sides of the same coin: **high cohesion** means everything inside a module belongs together and works on shared invariants; **SRP** means things that change for *different* reasons are kept apart. Applying SRP without respecting cohesion causes over-fragmentation ("ravioli code").
   - *Follow-up*: Give an example where splitting two methods would *hurt* design even though they sound different. Splitting `BankAccount.deposit()` and `BankAccount.withdraw()` into separate classes—both guard the same `balance >= 0` invariant and lock.

5. **Does `RegistrationService` violate SRP because it coordinates three dependencies (`repository`, `hasher`, `notifier`)?**
   - *Answer*: No—its single responsibility is **orchestrating the registration use case** (input validation + sequencing the collaborators). It contains zero crypto code, zero SQL, and zero SMTP logic. Coordination is a valid responsibility as long as the coordinator stays thin and delegates domain/infrastructure details.
   - *Follow-up*: When *does* a service class violate SRP? When a single `UserService` grows to own registration, billing, profile picture resizing, and analytics reporting—at that point split it into focused use-case services.
