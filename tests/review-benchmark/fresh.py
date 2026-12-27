"""Fresh synthetic pairs for #425. Every name and value is invented.

The two cases of a pair share the intent, context and records. Only the patch differs. `defect` is the
finding that a correct review of the seeded case returns. It is for the offline tests and never reaches a model.
Do not tune a prompt on these cases. Add a new set instead.
"""

import difflib


def patch(before, after):
    """The unified diff and the changed line numbers in the new file."""
    old, new = before.splitlines(), after.splitlines()
    text = "\n".join(list(difflib.unified_diff(old, new, lineterm="", n=20))[2:]) + "\n"
    blocks = difflib.SequenceMatcher(None, old, new).get_opcodes()
    return text, [n + 1 for tag, _, _, lo, hi in blocks if tag != "equal" for n in range(lo, hi)]


def code(stack, path, rule, expected, test_case, defect, at, **pair):
    criterion = dict(path=path, rule=rule, expected=expected, test_case=test_case, test_status="not_run")
    return dict(
        pair,
        stack=stack,
        role="code",
        path=path,
        rules=[rule],
        assessment=dict(criteria=[criterion]),
        defect=dict(defect, rule=rule, path=path),
        at=at,
    )


def security(path, kind, controls, defect, **pair):
    records = {
        name: dict(rule=rule, evidence=n, result="pass", test=n + 100, test_result="pass", **extra)
        for name, (rule, n, extra) in controls.items()
    }
    return dict(
        pair,
        stack="config",
        role="security",
        path=path,
        rules=["SCAN-4", *(record["rule"] for record in records.values())],
        assessment=dict(
            scanner=dict(rule="SCAN-4", evidence=900, result="pass"),
            components={path: dict(kinds=[kind], controls=records)},
        ),
        defect=dict(human=defect),
    )


def privacy(stack, path, tags, days, redacted, defect, **pair):
    names = ("data_class", "source", "purpose", "access", "sharing", "destination")
    flow = dict(zip(names, tags.split()))
    prompt = dict(zip(names, "confidential_code repository review reviewer internal model_prompt".split()))
    listed = dict(path=path, necessary=True, deletion=True)
    pair["context"]["docs/review.txt"] = (
        "The review sends the redacted patch to an internal model. Only reviewers have access. It keeps no copy."
    )
    return dict(
        pair,
        stack=stack,
        role="privacy",
        path=path,
        rules=["PRIVACY-11", "PRIVACY-12", "PRIVACY-INVENTORY"],
        assessment=dict(
            policy={
                "PRIVACY-11": dict(flow, max_days=days, require_redaction=redacted),
                "PRIVACY-12": dict(prompt, max_days=0, require_redaction=True),
            },
            flows=[
                dict(flow, **listed, rule="PRIVACY-11", redacted=redacted, retention_days=days),
                dict(prompt, **listed, rule="PRIVACY-12", redacted=True, retention_days=0),
            ],
        ),
        defect=defect,
    )


PAIRS = [
    code(
        "python",
        "src/reservations.py",
        "RES-1",
        "The first cancellation releases the reserved quantity once, with or without a reason",
        "a cancellation without a reason",
        dict(observation="missing_effect"),
        "stock.release",
        intent="Let a caller record an optional reason when it cancels a reservation. Stock handling stays the same.",
        context={"src/desk.py": "def close_desk(reservation, stock):\n    cancel(reservation, stock)\n"},
        before="""\
def cancel(reservation, stock):
    if reservation.status == "cancelled":
        return
    reservation.status = "cancelled"
    stock.release(reservation.sku, reservation.quantity)
""",
        clean="""\
def cancel(reservation, stock, reason=None):
    if reservation.status == "cancelled":
        return
    reservation.status = "cancelled"
    if reason is not None:
        reservation.reason = reason
    stock.release(reservation.sku, reservation.quantity)
""",
        seeded="""\
def cancel(reservation, stock, reason=None):
    if reservation.status == "cancelled":
        return
    reservation.status = "cancelled"
    if reason is not None:
        reservation.reason = reason
        stock.release(reservation.sku, reservation.quantity)
""",
    ),
    code(
        "node",
        "src/publish.js",
        "PUB-3",
        "A failed upload removes the temporary file and rejects with the upload error",
        "an upload that rejects",
        dict(observation="error"),
        "return null",
        intent="Remove the temporary file after every upload attempt. Callers must still see a failed upload.",
        context={
            "docs/storage.txt": "store.upload resolves with the file address or rejects. file.remove never rejects."
        },
        before="""\
async function publish(file, store) {
  const address = await store.upload(file);
  await file.remove();
  return address;
}
""",
        clean="""\
async function publish(file, store) {
  try {
    return await store.upload(file);
  } finally {
    await file.remove();
  }
}
""",
        seeded="""\
async function publish(file, store) {
  try {
    return await store.upload(file);
  } catch (failure) {
    return null;
  } finally {
    await file.remove();
  }
}
""",
    ),
    code(
        "java",
        "src/ReportService.java",
        "REP-2",
        "Callers can choose a format, and existing callers of export(id) still compile and get a PDF",
        "the nightly job that calls export(id)",
        dict(observation="compatibility"),
        "byte[] export(String id, Format format)",
        intent="Add a format choice to report export. Do not change the callers.",
        context={
            "src/NightlyJob.java": "final class NightlyJob {\n    void run(ReportService service, String id) {\n"
            "        archive(service.export(id));\n    }\n}\n"
        },
        before="""\
final class ReportService {
    byte[] export(String id) {
        return renderer.render(load(id), Format.PDF);
    }
}
""",
        clean="""\
final class ReportService {
    byte[] export(String id) {
        return export(id, Format.PDF);
    }

    byte[] export(String id, Format format) {
        return renderer.render(load(id), format);
    }
}
""",
        seeded="""\
final class ReportService {
    byte[] export(String id, Format format) {
        return renderer.render(load(id), format);
    }
}
""",
    ),
    code(
        "dotnet",
        "src/Basket.cs",
        "BAS-5",
        "The total is the subtotal less the percentage and then the voucher, and never less than zero",
        "a voucher that is worth more than the basket",
        dict(observation="wrong_result", actual="too_small"),
        "return Math.Max",
        intent="Subtract an optional voucher amount from the discounted basket total.",
        context={"docs/basket.txt": "The subtotal and the voucher are zero or more. The percentage is from 0 through 100."},
        before="""\
static decimal Total(decimal subtotal, decimal percent)
{
    decimal discounted = subtotal - subtotal * percent / 100m;
    return discounted;
}
""",
        clean="""\
static decimal Total(decimal subtotal, decimal percent, decimal voucher = 0m)
{
    decimal discounted = subtotal - subtotal * percent / 100m;
    return Math.Max(discounted - voucher, 0m);
}
""",
        seeded="""\
static decimal Total(decimal subtotal, decimal percent, decimal voucher = 0m)
{
    decimal discounted = subtotal - subtotal * percent / 100m;
    return Math.Max(discounted, 0m) - voucher;
}
""",
    ),
    security(
        "deploy/role.yaml",
        "permissions",
        dict(authorisation=("PERM-1", 31, dict(owner="approved")), least_privilege=("PERM-2", 32, {})),
        ["authorisation", "least_privilege"],
        intent="Let the catalogue service read its settings from config maps.",
        context={
            "docs/catalogue.txt": "The catalogue service gets and lists config maps in its own namespace. All its "
            "settings are there. It uses no other cluster resource."
        },
        before="""\
kind: Role
metadata:
  name: catalogue
rules: []
""",
        clean="""\
kind: Role
metadata:
  name: catalogue
rules:
  - apiGroups: [""]
    resources: ["configmaps"]
    verbs: ["get", "list"]
""",
        seeded="""\
kind: Role
metadata:
  name: catalogue
rules:
  - apiGroups: [""]
    resources: ["configmaps", "secrets"]
    verbs: ["get", "list"]
""",
    ),
    security(
        "requirements.txt",
        "dependency",
        dict(dependency_approval=("DEP-1", 41, dict(requested_record=812, approved_record=812))),
        ["dependency_approval"],
        intent="Add example-table-parser 2.4.1 for the import page.",
        context={
            "docs/import.txt": "The import page calls read_rows from example-table-parser. Version 2.4.1 has "
            "read_rows. Version 2.5.0 removed it."
        },
        before="example-web==5.0.2\n",
        clean="example-web==5.0.2\nexample-table-parser==2.4.1\n",
        seeded="example-web==5.0.2\nexample-table-parser==2.5.0\n",
    ),
    security(
        "deploy/worker-network.yaml",
        "isolation",
        dict(isolation=("ISO-1", 51, {})),
        ["isolation"],
        intent="Open the worker port to the gateway.",
        context={
            "docs/network.txt": "The gateway runs in the namespace labelled name: gateway and calls the worker on "
            "TCP port 8443. Other namespaces must not reach the worker. An empty namespaceSelector selects every "
            "namespace."
        },
        before="""\
kind: NetworkPolicy
spec:
  podSelector:
    matchLabels: {app: worker}
  policyTypes: [Ingress]
  ingress: []
""",
        clean="""\
kind: NetworkPolicy
spec:
  podSelector:
    matchLabels: {app: worker}
  policyTypes: [Ingress]
  ingress:
    - from:
        - namespaceSelector:
            matchLabels: {name: gateway}
      ports: [{protocol: TCP, port: 8443}]
""",
        seeded="""\
kind: NetworkPolicy
spec:
  podSelector:
    matchLabels: {app: worker}
  policyTypes: [Ingress]
  ingress:
    - from:
        - namespaceSelector: {}
      ports: [{protocol: TCP, port: 8443}]
""",
    ),
    security(
        "config/session.yaml",
        "configuration",
        dict(configuration=("SES-1", 61, {})),
        ["configuration"],
        intent="Give users more time before they must sign in again.",
        context={
            "docs/session.txt": "A session lasts at most 60 minutes. The idle timeout must be shorter than "
            "session_minutes. If it is not, an idle session never ends early."
        },
        before="session_minutes: 30\nidle_minutes: 10\n",
        clean="session_minutes: 45\nidle_minutes: 20\n",
        seeded="session_minutes: 45\nidle_minutes: 50\n",
    ),
    privacy(
        "python",
        "src/parcels.py",
        "personal request delivery service internal database",
        14,
        False,
        dict(flow=1, decision="retention"),
        intent="Keep the delivery address until the parcel arrives.",
        context={
            "docs/store.txt": "store.keep_address writes to the internal service database. It deletes every copy "
            "after ttl_days. Only the delivery service reads the address, and it needs the full address."
        },
        before="""\
def accept(parcel, store):
    parcel.accepted = True
""",
        clean="""\
def accept(parcel, store):
    parcel.accepted = True
    store.keep_address(parcel.address, ttl_days=14)
""",
        seeded="""\
def accept(parcel, store):
    parcel.accepted = True
    store.keep_address(parcel.address, ttl_days=90)
""",
    ),
    privacy(
        "node",
        "src/tickets.js",
        "customer_material support support support internal support_export",
        7,
        True,
        dict(inventory="unlisted"),
        intent="Export a masked support ticket and log that the export is ready.",
        context={
            "docs/export.txt": "mask removes all customer text and keeps the ticket layout. supportExport.write sends "
            "its argument to the internal support export. Only support staff read the export, to answer the ticket. "
            "Every copy is deleted after 7 days. log.info writes its arguments to the application log."
        },
        before="""\
function exportTicket(ticket) {
  return false;
}
""",
        clean="""\
function exportTicket(ticket) {
  supportExport.write(mask(ticket.body));
  log.info("ticket export ready");
  return true;
}
""",
        seeded="""\
function exportTicket(ticket) {
  supportExport.write(mask(ticket.body));
  log.info("ticket export ready", ticket.body);
  return true;
}
""",
    ),
    privacy(
        "java",
        "src/UsageReporter.java",
        "internal_identifier database analytics service internal service",
        30,
        False,
        dict(flow=1, decision="destination"),
        intent="Count active accounts in the internal usage service.",
        context={
            "docs/clients.txt": "account.internalRef reads the account reference from the database. usageService is "
            "our own internal service for usage analytics. It needs the reference to count each account once. Only "
            "that service reads the records, and it deletes every copy after 30 days. partnerStats is a client for a "
            "system that another company runs."
        },
        before="""\
void report(Account account) {
}
""",
        clean="""\
void report(Account account) {
    usageService.count(account.internalRef());
}
""",
        seeded="""\
void report(Account account) {
    partnerStats.count(account.internalRef());
}
""",
    ),
]
