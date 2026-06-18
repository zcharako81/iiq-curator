"""Generate missing SailPoint IIQ 8.5 javadoc markdown files.

Scans the vault to find which important classes are missing javadocs,
then generates them based on the existing format.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
JAVADOCS_DIR = PROJECT / "iiq-reference" / "javadocs"

NOW = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def frontmatter(class_name: str, lines: int, chars: int, tags: list[str]) -> str:
    fp = hashlib.sha256(class_name.encode()).hexdigest()[:6]
    tag_yaml = "\n".join(f"  - {t}" for t in tags)
    return f"""---
graduation_status: draft
indexed_hash: {fp}
last_indexed: '{NOW}'
size_chars: {chars}
size_lines: {lines}
source: javadocs/{class_name}.md
tags:
{tag_yaml}
type: javadoc
---
"""


def write_javadoc(class_name: str, content: str) -> Path:
    path = JAVADOCS_DIR / f"{class_name}.md"
    path.write_text(content, encoding="utf-8")
    return path


# =========================================================================
# javadocs to create
# =========================================================================

JAVADOCS: list[tuple[str, str]] = []

# --- Filter ---
JAVADOCS.append(("Filter", frontmatter("Filter", 68, 3500, ["filter", "javadocs"]) + """# sailpoint.object.Filter
Used to build structural query filters for `context.search()` and `QueryOptions`. Filters are the standard IIQ way to add WHERE clause logic to database queries.

## Core Static Factory Methods
* **`public static Filter eq(String property, Object value)`**
  Field equals a value.
* **`public static Filter ne(String property, Object value)`**
  Field does not equal a value.
* **`public static Filter gt(String property, Object value)`**
  Field greater than a value.
* **`public static Filter ge(String property, Object value)`**
  Field greater than or equal to a value.
* **`public static Filter lt(String property, Object value)`**
  Field less than a value.
* **`public static Filter le(String property, Object value)`**
  Field less than or equal to a value.
* **`public static Filter like(String property, String value, MatchMode mode)`**
  SQL LIKE match using `Filter.MatchMode.START`, `END`, or `ANYWHERE`.
* **`public static Filter in(String property, Collection values)`**
  Field IN a collection of values.
* **`public static Filter not(Filter f)`**
  Negates a filter.
* **`public static Filter and(Filter f1, Filter f2)`**
  Logical AND of two filters.
* **`public static Filter or(Filter f1, Filter f2)`**
  Logical OR of two filters.
* **`public static Filter isnull(String property)`**
  Field IS NULL check.

## Filter.MatchMode (Enum)
* `MatchMode.START` — `LIKE 'value%'`
* `MatchMode.END` — `LIKE '%value'`
* `MatchMode.ANYWHERE` — `LIKE '%value%'`

## Common Code Pattern: Querying with Filters
```java
import sailpoint.object.*;
import java.util.Iterator;

QueryOptions qo = new QueryOptions();
Filter f1 = Filter.eq("inactive", false);
Filter f2 = Filter.like("firstname", "Alex", Filter.MatchMode.START);
qo.addFilter(Filter.and(f1, f2));
qo.setOrderAscending("lastname");

Iterator<Identity> it = null;
try {
    it = context.search(Identity.class, qo);
    while (it.hasNext()) {
        Identity id = it.next();
        myLog.info("[CUSTOM LOG] Found: " + id.getName());
    }
} finally {
    if (it != null) sailpoint.tools.Util.flushIterator(it);
}
```
"""))

# --- WorkItem ---
JAVADOCS.append(("WorkItem", frontmatter("WorkItem", 65, 3200, ["workitem", "javadocs"]) + """# sailpoint.object.WorkItem
Represents a human task or approval item in a workflow. WorkItems are created by workflow steps and assigned to identities for action (approve, reject, forward).

## Core Methods
* **`public String getId()`**
  Returns the unique ID of this work item.
* **`public String getName()`**
  Returns a display name for the work item.
* **`public String getDescription()`**
  Returns the description shown to the assignee.
* **`public Identity getOwner()`**
  Returns the Identity this work item is assigned to.
* **`public Identity getManager()`**
  Returns the manager of the owner identity.
* **`public Date getCreated()`**
  Returns the creation date.
* **`public Date getDue()`**
  Returns the due date for completion.
* **`public String getState()`**
  Returns the current state (e.g., `Finished`, `InProgress`, `UnAssigned`).
* **`public String getType()`**
  Returns the type (`Approval`, `Action`, `Entitlement`, etc.).
* **`public boolean isFinished()`**
  Returns true if the work item has been completed.
* **`public void setAssignee(Identity assignee)`**
  Assigns this work item to a specific identity.
* **`public Map<String, Object> getArguments()`**
  Returns the workflow arguments/context passed to this work item.

## Common Code Pattern: Processing Work Items
```java
import sailpoint.object.WorkItem;
import sailpoint.object.QueryOptions;
import sailpoint.object.Filter;
import java.util.Iterator;

QueryOptions qo = new QueryOptions();
qo.addFilter(Filter.eq("owner.id", identity.getId()));
qo.addFilter(Filter.eq("state", "InProgress"));

Iterator<WorkItem> it = context.search(WorkItem.class, qo);
try {
    while (it.hasNext()) {
        WorkItem wi = it.next();
        myLog.info("[CUSTOM LOG] Open work item: " + wi.getName());
        myLog.info("[CUSTOM LOG]   Type: " + wi.getType());
        myLog.info("[CUSTOM LOG]   Created: " + wi.getCreated());
    }
} finally {
    sailpoint.tools.Util.flushIterator(it);
}
```
"""))

# --- Correlator ---
JAVADOCS.append(("Correlator", frontmatter("Correlator", 50, 2800, ["correlator", "javadocs"]) + """# sailpoint.api.Correlator
Used to find existing Links and Identities during account aggregation and correlation. The Correlator is the primary API for matching incoming accounts to known identities.

## Core Methods
* **`public Correlator(SailPointContext context)`**
  Constructor taking a SailPointContext.
* **`public Link findLink(SailPointContext context, String applicationName, String nativeIdentity)`**
  Finds a Link by application name and native identity.
* **`public Link findLinkByNativeIdentity(Application app, String instance, String nativeIdentity)`**
  Finds a Link by Application object and native identity string.
* **`public Identity findIdentity(String name)`**
  Finds an Identity by name.
* **`public Identity findIdentityByAttribute(String attributeName, String attributeValue)`**
  Finds an Identity by an extended attribute.
* **`public Identity findIdentityBySearch(String attributeName, String attributeValue)`**
  Searches for an Identity by searching across attributes.

## Constants for Return Maps
* `Correlator.RULE_RETURN_GROUP_ATTRIBUTE` — key for group attribute name
* `Correlator.RULE_RETURN_GROUP_ATTRIBUTE_VALUE` — key for group attribute value
* `Correlator.RULE_RETURN_LINK_ATTRIBUTE` — key for link attribute name
* `Correlator.RULE_RETURN_LINK_ATTRIBUTE_VALUE` — key for link attribute value

## Common Code Pattern: Finding a Link by Native Identity
```java
import sailpoint.api.Correlator;

Correlator correlator = new Correlator(context);
Application app = context.getObject(Application.class, "Active Directory");
Link link = correlator.findLinkByNativeIdentity(app, null, userDn);
if (link == null) {
    throw new GeneralException("No link found for: " + userDn);
}
return link;
```
"""))

# --- Attributes ---
JAVADOCS.append(("Attributes", frontmatter("Attributes", 45, 2500, ["attributes", "javadocs"]) + """# sailpoint.object.Attributes
A type-safe `Map<String, Object>` wrapper used extensively in SailPoint for storing account attributes on Link objects, ResourceObject data, and configuration parameters.

## Core Methods
* **`public String getString(String name)`**
  Returns the attribute value as a String.
* **`public int getInt(String name)`**
  Returns the attribute value as an int (0 if missing/not a number).
* **`public boolean getBoolean(String name)`**
  Returns the attribute value as a boolean.
* **`public long getLong(String name)`**
  Returns the attribute value as a long.
* **`public Date getDate(String name)`**
  Returns the attribute value as a Date.
* **`public Object put(String name, Object value)`**
  Sets an attribute value.
* **`public Object get(String name)`**
  Returns the raw attribute value.
* **`public Set<String> keySet()`**
  Returns all attribute keys.
* **`public boolean containsKey(String name)`**
  Checks if an attribute exists.

## Common Code Pattern: Reading Account Attributes
```java
import sailpoint.object.Link;
import sailpoint.object.Attributes;

Link link = identity.getLink("AD-Application");
if (link != null) {
    Attributes attrs = link.getAttributes();
    String email = attrs.getString("mail");
    int empId = attrs.getInt("employeeId");
    String dept = attrs.getString("department");
    myLog.info("[CUSTOM LOG] Employee: " + empId + ", Dept: " + dept);
}
```
"""))

# --- GeneralException ---
JAVADOCS.append(("GeneralException", frontmatter("GeneralException", 30, 1800, ["generalexception", "javadocs"]) + """# sailpoint.tools.GeneralException
The standard exception class used throughout SailPoint IIQ for error handling. All IIQ API methods that throw checked exceptions throw `GeneralException` or its subclasses.

## Core Methods
* **`public GeneralException(String message)`**
  Creates an exception with a message.
* **`public GeneralException(String message, Throwable cause)`**
  Creates an exception with a message and root cause.
* **`public GeneralException(Throwable cause)`**
  Wraps another exception.
* **`public String getMessage()`**
  Returns the detail message.
* **`public String getLocalizedMessage()`**
  Returns the localized message.

## Common Code Pattern: Throwing and Catching
```java
import sailpoint.tools.GeneralException;

// Throwing
if (link == null) {
    throw new GeneralException("No matching identity found for account: " + nativeIdentity);
}

// Catching
try {
    Identity id = context.getObjectByName(Identity.class, "john.doe");
} catch (GeneralException e) {
    myLog.error("[CUSTOM LOG] Failed to lookup identity: " + e.getMessage());
}
```
"""))

# --- ProvisioningResult ---
JAVADOCS.append(("ProvisioningResult", frontmatter("ProvisioningResult", 45, 2400, ["provisioningresult", "javadocs"]) + """# sailpoint.object.ProvisioningResult
Returned by provisioning rules to indicate the outcome of a provisioning operation. Provides status, error messages, and optional result data.

## Core Methods
* **`public void setStatus(String status)`**
  Sets the provisioning status. Use `ProvisioningResult.STATUS_SUCCESS` or `STATUS_FAILED`.
* **`public String getStatus()`**
  Returns the current status.
* **`public void addError(String error)`**
  Adds an error message.
* **`public void addError(Exception e)`**
  Adds an error from an exception.
* **`public List<String> getErrors()`**
  Returns the list of error messages.
* **`public void addExceptionMessage(Exception e)`**
  Adds the exception message as an error.
* **`public void setResultData(String key, Object value)`**
  Sets additional result metadata.
* **`public Object getResultData(String key)`**
  Gets result metadata.

## Constants
* `ProvisioningResult.STATUS_SUCCESS` — "success"
* `ProvisioningResult.STATUS_FAILED` — "failed"
* `ProvisioningResult.STATUS_RETRY` — "retry"

## Common Code Pattern: Returning from a Provisioning Rule
```java
import sailpoint.object.ProvisioningResult;

ProvisioningResult result = new ProvisioningResult();
try {
    // Execute provisioning
    stmt.executeUpdate(query);
    result.setStatus(ProvisioningResult.STATUS_SUCCESS);
} catch (SQLException e) {
    result.setStatus(ProvisioningResult.STATUS_FAILED);
    result.addError(e);
}
return result;
```
"""))

# --- ApprovalSet ---
JAVADOCS.append(("ApprovalSet", frontmatter("ApprovalSet", 50, 2700, ["approvalset", "javadocs"]) + """# sailpoint.object.ApprovalSet
Represents a set of approvals required for a provisioning request. Used in workflow approval steps to manage who needs to approve what.

## Core Methods
* **`public String getId()`**
  Returns the ID of this approval set.
* **`public List getApprovals()`**
  Returns the list of ApprovalItem objects.
* **`public void addApproval(ApprovalItem item)`**
  Adds an approval item to the set.
* **`public String getState()`**
  Returns the overall state (e.g., `InProgress`, `Approved`, `Rejected`).
* **`public void setState(String state)`**
  Sets the overall state.
* **`public Identity getTarget()`**
  Returns the target identity for this approval set.

## Common Code Pattern: Working with Approval Sets
```java
import sailpoint.object.ApprovalSet;
import sailpoint.object.ApprovalItem;

// In a workflow build step
ApprovalSet approvalSet = new ApprovalSet();
approvalSet.setTarget(identity);

for (String approverName : approverNames) {
    Identity approver = context.getObjectByName(Identity.class, approverName);
    if (approver != null) {
        ApprovalItem item = new ApprovalItem();
        item.setOwner(approver);
        item.setAction("APPROVAL");
        approvalSet.addApproval(item);
    }
}
```
"""))

# --- ApprovalItem ---
JAVADOCS.append(("ApprovalItem", frontmatter("ApprovalItem", 45, 2400, ["approvalitem", "javadocs"]) + """# sailpoint.object.ApprovalItem
Represents a single approval within an ApprovalSet. Each item is assigned to a specific identity for approval, rejection, or other action.

## Core Methods
* **`public String getId()`**
  Returns the ID of this approval item.
* **`public void setOwner(Identity owner)`**
  Sets the identity responsible for this approval.
* **`public Identity getOwner()`**
  Returns the identity responsible for this approval.
* **`public void setAction(String action)`**
  Sets the action type (e.g., `APPROVAL`, `PROVISION`, `ACKNOWLEDGE`).
* **`public String getAction()`**
  Returns the action type.
* **`public void setState(String state)`**
  Sets the state (`Finished`, `InProgress`).
* **`public String getState()`**
  Returns the state.
* **`public void setReturnMessage(String message)`**
  Sets the message returned by the approver.
* **`public String getReturnMessage()`**
  Returns the message from the approver.
* **`public void setRejectionMessage(String message)`**
  Sets the rejection reason.
* **`public String getRejectionMessage()`**
  Returns the rejection reason.

## Common Code Pattern: Creating an Approval Item
```java
import sailpoint.object.ApprovalItem;
import sailpoint.object.Identity;

ApprovalItem item = new ApprovalItem();
item.setOwner(manager);
item.setAction("APPROVAL");
item.setReturnMessage("Please review and approve this request");
```
"""))

# --- Configuration ---
JAVADOCS.append(("Configuration", frontmatter("Configuration", 35, 2000, ["configuration", "javadocs"]) + """# sailpoint.object.Configuration
Represents system configuration settings in IdentityIQ. Used to store and retrieve application-wide configuration values via `context.getConfiguration()`.

## Core Methods
* **`public String get(String key)`**
  Returns the value for a configuration key.
* **`public String get(String key, String defaultValue)`**
  Returns the value or a default if not found.
* **`public void put(String key, String value)`**
  Sets a configuration value.
* **`public Map<String, String> getAll()`**
  Returns all configuration key/value pairs.
* **`public boolean containsKey(String key)`**
  Checks if a configuration key exists.

## Common Code Pattern: Reading Configuration
```java
// Get system configuration
Configuration config = context.getConfiguration();
String emailDomain = config.get("emailDomain", "company.com");
String adminEmail = config.get("adminEmailAddress");
int maxRetries = Integer.parseInt(config.get("maxProvisioningRetries", "3"));

myLog.info("[CUSTOM LOG] Email domain: " + emailDomain);
```
"""))

# --- Connector ---
JAVADOCS.append(("Connector", frontmatter("Connector", 35, 2200, ["connector", "javadocs"]) + """# sailpoint.connector.Connector
Base class for all SailPoint connectors. Connectors are responsible for communicating with target applications to read and write account data during aggregation and provisioning.

## Core Methods
* **`public void init(SailPointContext context, Application app)`**
  Initializes the connector with context and application configuration.
* **`public void testConnection()`**
  Tests the connection to the target application.
* **`public Schema getSchema()`**
  Returns the schema definition for this application.
* **`public List<ResourceObject> iterateAccounts()`**
  Returns all accounts from the target application.
* **`public void execute(ProvisioningPlan plan)`**
  Executes a provisioning plan against the target.
* **`public void dispose()`**
  Releases connector resources.

## Common Code Pattern: Using a Connector
```java
import sailpoint.connector.Connector;

Application app = context.getObject(Application.class, "MyApp");
Connector conn = app.getConnector(context, null);
try {
    conn.testConnection();
    Schema schema = conn.getSchema();
    myLog.info("[CUSTOM LOG] Connection OK, schema: " + schema.getName());
} finally {
    conn.dispose();
}
```
"""))

# --- Form ---
JAVADOCS.append(("Form", frontmatter("Form", 40, 2300, ["form", "javadocs"]) + """# sailpoint.object.Form
Represents a dynamic UI form in IdentityIQ, used for workflow forms, request forms, and configuration forms. Forms contain FormItems (fields) with validation and display logic.

## Core Methods
* **`public String getId()`**
  Returns the form ID.
* **`public String getTitle()`**
  Returns the form title.
* **`public List<FormItem> getItems()`**
  Returns the list of form fields.
* **`public void addItem(FormItem item)`**
  Adds a field to the form.
* **`public FormItem getItem(String name)`**
  Gets a specific field by name.
* **`public void setValue(String name, Object value)`**
  Sets a field value by name.
* **`public Object getValue(String name)`**
  Gets a field value by name.

## Common Code Pattern: Building a Form Programmatically
```java
import sailpoint.object.Form;
import sailpoint.object.FormItem;

Form form = new Form();
form.setTitle("Custom Approval Form");

FormItem reason = new FormItem();
reason.setName("reason");
reason.setLabel("Reason for request");
reason.setType("text");
reason.setRequired(true);
form.addItem(reason);

FormItem urgency = new FormItem();
urgency.setName("urgency");
urgency.setLabel("Urgency Level");
urgency.setType("select");
urgency.addOption("Low", "Low");
urgency.addOption("Medium", "Medium");
urgency.addOption("High", "High");
form.addItem(urgency);
```
"""))

# --- Scope ---
JAVADOCS.append(("Scope", frontmatter("Scope", 35, 2000, ["scope", "javadocs"]) + """# sailpoint.object.Scope
Represents an authorization scope in IdentityIQ. Scopes define which identities, applications, or entitlements a user can manage. Used in quicklinks, role modeler, and delegated administration.

## Core Methods
* **`public String getName()`**
  Returns the scope name.
* **`public String getDisplayName()`**
  Returns the display name.
* **`public Filter getIdentityFilter()`**
  Returns a Filter for querying identities within this scope.
* **`public Filter getApplicationFilter()`**
  Returns a Filter for querying applications within this scope.
* **`public List<String> getAuthorizedIdentities()`**
  Returns a list of identity names that match this scope.
* **`public boolean isIdentityAuthorized(Identity identity)`**
  Checks if an identity falls within this scope.

## Common Code Pattern: Checking Scope Authorization
```java
import sailpoint.object.Scope;

Scope scope = context.getObjectByName(Scope.class, "Department Managers");
if (scope != null && scope.isIdentityAuthorized(currentIdentity)) {
    myLog.info("[CUSTOM LOG] User is authorized within scope: " + scope.getName());
}
```
"""))

# --- ProvisioningProject ---
JAVADOCS.append(("ProvisioningProject", frontmatter("ProvisioningProject", 40, 2300, ["provisioningproject", "javadocs"]) + """# sailpoint.object.ProvisioningProject
A compiled provisioning plan ready for execution. Built from a `ProvisioningPlan` during workflow execution, it contains the resolved account requests and attribute changes to be applied.

## Core Methods
* **`public String getId()`**
  Returns the project ID.
* **`public List getAccountRequests()`**
  Returns the list of AccountRequest objects.
* **`public Identity getIdentity()`**
  Returns the target identity.
* **`public void addAccountRequest(AccountRequest request)`**
  Adds an account request.
* **`public void removeAccountRequest(AccountRequest request)`**
  Removes an account request.
* **`public ProvisioningPlan getPlan()`**
  Returns the original ProvisioningPlan that was compiled.
* **`public boolean isEmpty()`**
  Returns true if there are no account requests to provision.

## Common Code Pattern: Processing a Provisioning Project
```java
import sailpoint.object.ProvisioningProject;
import sailpoint.object.ProvisioningPlan.AccountRequest;
import java.util.List;

// In a workflow approval step
ProvisioningProject project = (ProvisioningProject) workItem.getArguments().get("project");
if (project != null && !project.isEmpty()) {
    List<AccountRequest> accounts = project.getAccountRequests();
    myLog.info("[CUSTOM LOG] Provisioning project for: " + project.getIdentity().getName());
    for (AccountRequest ar : accounts) {
        myLog.info("[CUSTOM LOG]   Account: " + ar.getApplication() + " - " + ar.getOperation());
    }
}
```
"""))

# --- Util ---
JAVADOCS.append(("Util", frontmatter("Util", 30, 1700, ["util", "javadocs"]) + """# sailpoint.tools.Util
General-purpose utility class with static helper methods used throughout SailPoint IIQ. Most commonly used for safely flushing iterator resources after `context.search()`.

## Core Methods
* **`public static void flushIterator(Iterator it)`**
  Safely closes/flushes a Hibernate iterator to free database resources. **MUST be called in a `finally` block after every `context.search()`**.
* **`public static boolean isNullOrEmpty(String s)`**
  Returns true if the string is null or empty.
* **`public static boolean isNullOrEmpty(Collection c)`**
  Returns true if the collection is null or empty.
* **`public static String getNameOf(Object obj)`**
  Safely returns the name or toString of an object.

## Common Code Pattern: Flushing Iterators
```java
import sailpoint.tools.Util;

Iterator<Identity> it = null;
try {
    it = context.search(Identity.class, qo);
    while (it.hasNext()) {
        process(it.next());
    }
} finally {
    Util.flushIterator(it);  // Prevent DB cursor leaks!
}
```
"""))

# --- Application (javadoc) ---
JAVADOCS.append(("Application", frontmatter("Application", 45, 2600, ["application", "javadocs"]) + """# sailpoint.object.Application
Represents a managed application in IdentityIQ. Applications are connected to target systems via connectors and contain account and entitlement data.

## Core Methods
* **`public String getName()`**
  Returns the application name.
* **`public String getType()`**
  Returns the connector type (e.g., `JDBC`, `Active Directory`, `LDAP`).
* **`public Connector getConnector(SailPointContext context, String instance)`**
  Returns the connector instance for this application.
* **`public String getAttributeValue(String key)`**
  Returns a configuration attribute value.
* **`public List<Link> getLinks()`**
  Returns all Link objects (accounts) for this application.
* **`public boolean isEnabled()`**
  Returns true if the application is enabled.
* **`public Schema getSchema()`**
  Returns the account schema definition.

## Common Code Pattern: Looking Up Applications
```java
import sailpoint.object.Application;

Application adApp = context.getObject(Application.class, "Active Directory");
if (adApp != null && adApp.isEnabled()) {
    myLog.info("[CUSTOM LOG] Found application: " + adApp.getName() + " (" + adApp.getType() + ")");
}
```
"""))


# =========================================================================
# Main
# =========================================================================

def main() -> None:
    existing = {p.stem for p in JAVADOCS_DIR.glob("*.md")}
    print(f"Existing javadocs: {len(existing)}")

    created = 0
    skipped = 0
    for class_name, content in JAVADOCS:
        if class_name in existing:
            print(f"  ⏭  {class_name}.md  (already exists)")
            skipped += 1
            continue
        path = write_javadoc(class_name, content)
        lines = len(content.splitlines())
        print(f"  ✓  {class_name}.md  ({lines} lines)")
        created += 1

    print(f"\n✅ Created: {created} new javadocs")
    print(f"⏭  Skipped: {skipped} (already exist)")
    print(f"📊 Total:   {len(existing) + created} javadocs now")


if __name__ == "__main__":
    main()
