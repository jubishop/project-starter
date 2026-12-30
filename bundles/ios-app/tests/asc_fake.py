"""A fake App Store Connect API for the ios-app bundle's release tests.

It serves each call the client makes from in-memory state, pages every list two resources at a time so the client
follows Apple's links, and verifies each request's ES256 token against the API key's public key with openssl.
calls records each request, and hits names each route served, so a test module can require that its tests reached
every route of its family. The fake xcodebuild reports an upload with POST /fake/upload. Nothing reaches Apple.
"""

import base64
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
from urllib.parse import parse_qsl, urlencode, urlsplit

sys.path.append(str(Path(__file__).resolve().parents[3] / "tests"))
from _local_server import LocalServer  # noqa: E402

PAGE = 2
# TestFlight builds expire this long after their upload.
LIFETIME = timedelta(days=90)
ROUTES = []


def route(family, method, pattern):
    def register(handler):
        ROUTES.append((family, method, re.compile(pattern), handler))
        return handler
    return register


def resource(kind, identifier, attributes, relationships=None):
    found = {"type": kind, "id": identifier, "attributes": attributes}
    if relationships is not None:
        found["relationships"] = relationships
    return found


def link(kind, identifier):
    return {"data": {"type": kind, "id": identifier} if identifier else None}


def der_integer(value):
    value = value.lstrip(b"\0") or b"\0"
    if value[0] & 0x80:
        value = b"\0" + value
    return b"\x02" + bytes([len(value)]) + value


class Refusal(Exception):
    def __init__(self, status, detail, code=None):
        super().__init__(detail)
        self.status = status
        self.error = {"title": "Refused", "detail": detail, **({"code": code} if code else {})}


class AppStoreConnect:
    """State: one app, its groups, builds, testers, App Store versions, and review submissions."""

    def __init__(self, public_key, key_id, issuer_id, bundle_id):
        self.public_key, self.key_id, self.issuer_id = public_key, key_id, issuer_id
        self.app = {"id": "app-1", "bundleId": bundle_id, "name": "Fixture App", "primaryLocale": "en-US"}
        self.groups, self.builds, self.testers, self.versions, self.reviews = {}, {}, {}, {}, {}
        self.tester_apps = {}
        self.calls, self.hits, self.failures, self.verified = [], set(), {}, set()
        # The method and path of each request whose next answer is to be cut short.
        self.cut_short = []
        self.lock = threading.Lock()
        self.counter = 0
        # The state that App Review gives a version submitted to it.
        self.review_state = "WAITING_FOR_REVIEW"
        # How many days ago the builds that the fake xcodebuild uploads arrived.
        self.upload_age = 0

        fake = self

        class Handler(BaseHTTPRequestHandler):
            def answer(handler, method):
                parts = urlsplit(handler.path)
                length = int(handler.headers.get("Content-Length") or 0)
                body = json.loads(handler.rfile.read(length)) if length else None
                params = dict(parse_qsl(parts.query))
                status, payload = fake.serve(method, parts.path, params, body, handler.headers.get("Authorization"))
                data = json.dumps(payload).encode() if payload is not None else b""
                handler.send_response(status)
                handler.send_header("Content-Type", "application/json")
                # The connection closes after the answer, so one that promised more bytes ends partway.
                missing = 5 if (method, parts.path) in fake.cut_short else 0
                if missing:
                    fake.cut_short.remove((method, parts.path))
                handler.send_header("Content-Length", str(len(data) + missing))
                handler.end_headers()
                handler.wfile.write(data)

            def do_GET(handler):
                handler.answer("GET")

            def do_POST(handler):
                handler.answer("POST")

            def do_PATCH(handler):
                handler.answer("PATCH")

            def do_DELETE(handler):
                handler.answer("DELETE")

            def log_message(handler, *args):
                pass

        self.server = LocalServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def next_id(self, kind):
        self.counter += 1
        return f"{kind}-{self.counter}"

    # Setup

    def add_group(self, name, internal=False, all_builds=False):
        identifier = self.next_id("group")
        self.groups[identifier] = {"name": name, "isInternalGroup": internal, "hasAccessToAllBuilds": all_builds,
                                   "builds": [], "testers": []}
        return identifier

    def add_build(self, version, number, external="READY_FOR_BETA_SUBMISSION", internal="READY_FOR_BETA_TESTING",
                  groups=(), polls=0, encryption=False, submitted=None):
        identifier = f"build-{number}"
        self.counter += 1
        self.builds[identifier] = {
            "version": str(number), "preRelease": version, "expired": False, "processingState": "VALID",
            "usesNonExemptEncryption": encryption, "buildAudienceType": "APP_STORE_ELIGIBLE", "external": external,
            "internal": internal, "uploaded": self.counter, "localizations": {}, "polls": polls,
            "submitted": submitted, "group404s": 0, "age": 0, "installs": 0}
        for group in groups:
            self.groups[group]["builds"].append(identifier)
        return identifier

    def age(self, build, days):
        """Have the build's upload be this many days ago, which expires one of 90 or more."""
        self.builds[build].update(age=days, expired=timedelta(days=days) >= LIFETIME)

    def add_tester(self, email, state="ACCEPTED", groups=(), first="", last="", invite="EMAIL", app="app-1"):
        """Add a tester record, which belongs to one app, so a person who tests two apps has two."""
        identifier = self.next_id("tester")
        self.testers[identifier] = {"email": email, "firstName": first, "lastName": last, "inviteType": invite,
                                    "state": state}
        self.tester_apps[identifier] = app
        for group in groups:
            self.groups[group]["testers"].append(identifier)
        return identifier

    def add_version(self, version, state, build=None, notes=None):
        identifier = self.next_id("version")
        self.versions[identifier] = {"versionString": version, "appVersionState": state,
                                     "releaseType": "AFTER_APPROVAL", "build": build,
                                     "localizations": {self.next_id("localization"): {"locale": "en-US",
                                                                                     "whatsNew": notes}}}
        return identifier

    def add_review(self, state, items):
        identifier = self.next_id("review")
        self.reviews[identifier] = {"state": state, "items": list(items)}
        return identifier

    def fail(self, method, path, status=500, detail="Apple is unavailable", times=1, associated=None, code=None):
        """Refuse the next requests, with any code and associated errors, which Apple maps from each resource at
        fault."""
        error = {"title": "Refused", "detail": detail, **({"code": code} if code else {})}
        if associated:
            error["meta"] = {"associatedErrors": associated}
        self.failures[(method, path)] = [(status, error)] * times

    def requests(self, method=None, path=None):
        return [call for call in self.calls if (method is None or call["method"] == method)
                and (path is None or re.fullmatch(path, call["path"]))]

    def missing(self, family):
        return sorted(f"{method} {pattern.pattern}" for kind, method, pattern, _ in ROUTES
                      if kind == family and (method, pattern.pattern) not in self.hits)

    # Serving

    def authorized(self, header):
        if not header or not header.startswith("Bearer "):
            return False
        token = header[7:]
        if token in self.verified:
            return True
        try:
            encoded_header, encoded_claims, encoded_signature = token.split(".")

            def decode(part):
                return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))

            header_json, claims = json.loads(decode(encoded_header)), json.loads(decode(encoded_claims))
            signature = decode(encoded_signature)
        except (ValueError, TypeError):
            return False
        if (header_json != {"alg": "ES256", "kid": self.key_id, "typ": "JWT"} or claims.get("iss") != self.issuer_id
                or claims.get("aud") != "appstoreconnect-v1" or not 0 < claims["exp"] - claims["iat"] <= 20 * 60
                or len(signature) != 64):
            return False
        der = der_integer(signature[:32]) + der_integer(signature[32:])
        with open(self.public_key + ".sig", "wb") as stream:
            stream.write(b"\x30" + bytes([len(der)]) + der)
        result = subprocess.run(["openssl", "dgst", "-sha256", "-verify", self.public_key, "-signature",
                                 self.public_key + ".sig"], input=f"{encoded_header}.{encoded_claims}".encode(),
                                capture_output=True)
        if result.returncode:
            return False
        self.verified.add(token)
        return True

    def serve(self, method, path, params, body, authorization):
        with self.lock:
            if path == "/fake/upload":
                self.add_build(body["version"], body["build"], polls=body["polls"],
                               external="READY_FOR_BETA_SUBMISSION", internal="READY_FOR_BETA_TESTING")
                self.age(f"build-{body['build']}", self.upload_age)
                return 200, {}
            if not self.authorized(authorization):
                return 401, {"errors": [{"title": "Unauthorized", "detail": "invalid token"}]}
            self.calls.append({"method": method, "path": path, "params": params, "body": body})
            for _, verb, pattern, handler in ROUTES:
                match = pattern.fullmatch(path) if verb == method else None
                if match:
                    self.hits.add((verb, pattern.pattern))
                    queued = self.failures.get((method, path))
                    if queued:
                        status, error = queued.pop(0)
                        return status, {"errors": [error]}
                    try:
                        return 200, handler(self, params, body, *match.groups())
                    except Refusal as refusal:
                        return refusal.status, {"errors": [refusal.error]}
            return 500, {"errors": [{"title": "Unexpected", "detail": f"no fake route for {method} {path}"}]}

    def page(self, path, params, data, included=()):
        """One page of a list of at most PAGE resources, with a link to the next."""
        start = int(params.get("cursor", 0))
        size = min(PAGE, int(params.get("limit", 50)))
        page = {"data": data[start:start + size], "included": list(included)}
        if start + size < len(data):
            page["links"] = {"next": self.url + path + "?" + urlencode({**params, "cursor": start + size})}
        return page

    def installable(self, group):
        """Whether the group has an unexpired build its testers can install, which for an external group Beta App
        Review must have approved."""
        found = self.groups[group]
        internal = found["isInternalGroup"]
        builds = self.builds if internal and found["hasAccessToAllBuilds"] else found["builds"]
        kind, states = (("internal", ("READY_FOR_BETA_TESTING", "IN_BETA_TESTING")) if internal
                        else ("external", ("BETA_APPROVED", "IN_BETA_TESTING")))
        return any(self.builds[build][kind] in states and not self.builds[build]["expired"] for build in builds)

    # Resources

    def build_resource(self, identifier, include=""):
        build = self.builds[identifier]
        review = f"review-{identifier}" if build["submitted"] else None
        uploaded = datetime.now(timezone.utc) - timedelta(days=build["age"])
        found = resource("builds", identifier, {
            "version": build["version"], "expired": build["expired"], "processingState": build["processingState"],
            "usesNonExemptEncryption": build["usesNonExemptEncryption"],
            "buildAudienceType": build["buildAudienceType"], "uploadedDate": uploaded.isoformat(),
            "expirationDate": (uploaded + LIFETIME).isoformat()}, {
            "buildBetaDetail": link("buildBetaDetails", f"detail-{identifier}"),
            "preReleaseVersion": link("preReleaseVersions", f"prerelease-{identifier}"),
            "betaAppReviewSubmission": link("betaAppReviewSubmissions", review)})
        included = []
        if "buildBetaDetail" in include:
            included.append(resource("buildBetaDetails", f"detail-{identifier}", {
                "externalBuildState": build["external"], "internalBuildState": build["internal"]}))
        if "preReleaseVersion" in include:
            included.append(resource("preReleaseVersions", f"prerelease-{identifier}",
                                     {"version": build["preRelease"], "platform": "IOS"}))
        if "betaAppReviewSubmission" in include and review:
            included.append(resource("betaAppReviewSubmissions", review, {"submittedDate": build["submitted"]}))
        return found, included

    def group_resource(self, identifier):
        group = self.groups[identifier]
        return resource("betaGroups", identifier, {key: group[key] for key in (
            "name", "isInternalGroup", "hasAccessToAllBuilds")})

    def tester_resource(self, identifier):
        return resource("betaTesters", identifier, dict(self.testers[identifier]))

    def version_resource(self, identifier):
        version = self.versions[identifier]
        found = resource("appStoreVersions", identifier, {key: version[key] for key in (
            "versionString", "appVersionState", "releaseType")}, {"build": link("builds", version["build"])})
        included = [self.build_resource(version["build"])[0]] if version["build"] else []
        return found, included


def builds_of_version(fake, version):
    return [identifier for identifier, build in fake.builds.items() if build["preRelease"] == version]


@route("testflight", "GET", r"/v1/apps")
def apps(fake, params, body):
    found = [fake.app] if params.get("filter[bundleId]") == fake.app["bundleId"] else []
    return {"data": [resource("apps", app["id"], {key: app[key] for key in ("bundleId", "name", "primaryLocale")})
                     for app in found]}


@route("testflight", "GET", r"/v1/apps/app-1/betaGroups")
def beta_groups(fake, params, body):
    return fake.page("/v1/apps/app-1/betaGroups", params, [fake.group_resource(group) for group in fake.groups])


@route("testflight", "GET", r"/v1/builds")
def list_builds(fake, params, body):
    found = sorted(fake.builds, key=lambda identifier: fake.builds[identifier]["uploaded"],
                   reverse=params.get("sort") == "-uploadedDate")
    if "filter[betaGroups]" in params:
        found = [build for build in found if build in fake.groups[params["filter[betaGroups]"]]["builds"]]
    if "filter[expired]" in params:
        found = [build for build in found if str(fake.builds[build]["expired"]).lower() == params["filter[expired]"]]
    if "filter[preReleaseVersion.version]" in params:
        found = [build for build in found if fake.builds[build]["preRelease"] == params[
            "filter[preReleaseVersion.version]"]]
    processing = set()
    if "filter[version]" in params:
        found = [build for build in found if fake.builds[build]["version"] == params["filter[version]"]]
        # The processing wait asks for one build, which Apple reports as processing for its first polls.
        for build in found:
            if fake.builds[build]["polls"]:
                fake.builds[build]["polls"] -= 1
                processing.add(build)
    resources, included = [], []
    for build in found:
        found_resource, extra = fake.build_resource(build, params.get("include", ""))
        if build in processing:
            found_resource["attributes"]["processingState"] = "PROCESSING"
        resources.append(found_resource)
        included += extra
    return fake.page("/v1/builds", params, resources, included)


@route("testflight", "GET", r"/v1/builds/(build-\d+)")
def get_build(fake, params, body, build):
    found, included = fake.build_resource(build, params.get("include", ""))
    return {"data": found, "included": included}


@route("testflight", "PATCH", r"/v1/builds/(build-\d+)")
def expire_build(fake, params, body, build):
    if fake.builds[build]["external"] == "IN_BETA_REVIEW":
        raise Refusal(409, "The build is in review")
    fake.builds[build].update(expired=body["data"]["attributes"]["expired"], external="EXPIRED")
    return {"data": fake.build_resource(build)[0]}


@route("testflight", "GET", r"/v1/builds/(build-\d+)/betaBuildLocalizations")
def what_to_test(fake, params, body, build):
    return {"data": [resource("betaBuildLocalizations", f"whats-{build}-{locale}", {"locale": locale,
                                                                                   "whatsNew": text})
                     for locale, text in fake.builds[build]["localizations"].items()]}


@route("testflight", "POST", r"/v1/betaBuildLocalizations")
def add_what_to_test(fake, params, body):
    build = body["data"]["relationships"]["build"]["data"]["id"]
    attributes = body["data"]["attributes"]
    fake.builds[build]["localizations"][attributes["locale"]] = attributes["whatsNew"]
    return {"data": resource("betaBuildLocalizations", f"whats-{build}-{attributes['locale']}", attributes)}


@route("testflight", "PATCH", r"/v1/betaBuildLocalizations/whats-(build-\d+)-(.+)")
def change_what_to_test(fake, params, body, build, locale):
    fake.builds[build]["localizations"][locale] = body["data"]["attributes"]["whatsNew"]
    return {"data": body["data"]}


@route("testflight", "GET", r"/v1/betaGroups")
def groups_of_build(fake, params, body):
    found = [group for group, value in fake.groups.items() if params["filter[builds]"] in value["builds"]]
    return fake.page("/v1/betaGroups", params, [fake.group_resource(group) for group in found])


@route("testflight", "POST", r"/v1/betaGroups/(group-\d+)/relationships/builds")
def add_build_to_group(fake, params, body, group):
    build = body["data"][0]["id"]
    if fake.builds[build]["group404s"]:
        fake.builds[build]["group404s"] -= 1
        raise Refusal(404, "There is no resource of type 'builds' with id")
    if build not in fake.groups[group]["builds"]:
        fake.groups[group]["builds"].append(build)
    if fake.groups[group]["isInternalGroup"]:
        fake.builds[build]["internal"] = "IN_BETA_TESTING"
    return None


@route("testflight", "POST", r"/v1/betaAppReviewSubmissions")
def submit_for_beta_review(fake, params, body):
    build = body["data"]["relationships"]["build"]["data"]["id"]
    version = fake.builds[build]["preRelease"]
    if any(fake.builds[other]["external"] in ("WAITING_FOR_BETA_REVIEW", "IN_BETA_REVIEW")
           for other in builds_of_version(fake, version) if other != build):
        raise Refusal(422, "Another build is in review")
    fake.builds[build].update(external="WAITING_FOR_BETA_REVIEW", submitted="2026-12-16T10:00:00Z")
    return {"data": resource("betaAppReviewSubmissions", f"review-{build}", {})}


@route("refresh", "GET", r"/v1/builds/(build-\d+)/metrics/betaBuildUsages")
def build_usage(fake, params, body, build):
    values = {"crashCount": 0, "installCount": fake.builds[build]["installs"], "sessionCount": 0}
    return {"data": [{"type": "betaBuildUsages", "dataPoints": [{"values": values}]}]}


@route("testers", "GET", r"/v1/betaTesters")
def find_testers(fake, params, body):
    found = [tester for tester, value in fake.testers.items() if value["email"].lower() == params[
        "filter[email]"].lower()]
    if "filter[betaGroups]" in params:
        found = [tester for tester in found if tester in fake.groups[params["filter[betaGroups]"]]["testers"]]
    if "filter[apps]" in params:
        found = [tester for tester in found if fake.tester_apps[tester] == params["filter[apps]"]]
    return fake.page("/v1/betaTesters", params, [fake.tester_resource(tester) for tester in found])


@route("testers", "GET", r"/v1/betaGroups/(group-\d+)/betaTesters")
def testers_of_group(fake, params, body, group):
    return fake.page(f"/v1/betaGroups/{group}/betaTesters", params,
                     [fake.tester_resource(tester) for tester in fake.groups[group]["testers"]])


@route("testers", "POST", r"/v1/betaGroups/(group-\d+)/relationships/betaTesters")
def add_testers_to_group(fake, params, body, group):
    # Apple refused an internal group another app's tester on 2026-12-25; whether an external group takes one is
    # unverified.
    if fake.groups[group]["isInternalGroup"] and any(fake.tester_apps[item["id"]] != fake.app["id"]
                                                     for item in body["data"]):
        raise Refusal(409, "Tester(s) cannot be assigned")
    for item in body["data"]:
        if item["id"] not in fake.groups[group]["testers"]:
            fake.groups[group]["testers"].append(item["id"])
    return None


@route("testers", "POST", r"/v1/betaTesters")
def create_tester(fake, params, body):
    groups = [item["id"] for item in body["data"]["relationships"]["betaGroups"]["data"]]
    state = "INVITED" if any(map(fake.installable, groups)) else "NOT_INVITED"
    tester = fake.add_tester(body["data"]["attributes"]["email"], state, groups)
    return {"data": fake.tester_resource(tester)}


@route("testers", "POST", r"/v1/betaTesterInvitations")
def invite_tester(fake, params, body):
    tester = body["data"]["relationships"]["betaTester"]["data"]["id"]
    # Two other clients of the API saw Apple answer so, for a group without a build and for one whose build review
    # hadn't approved; no refusal has been seen here.
    if not any(tester in group["testers"] and fake.installable(name) for name, group in fake.groups.items()):
        raise Refusal(409, "The tester cannot be invited because the groups they belong to have no installable builds.",
                      "STATE_ERROR.TESTER_INVITE.NO_INSTALLABLE_BUILDS")
    fake.testers[tester]["state"] = "INVITED"
    return {"data": resource("betaTesterInvitations", fake.next_id("invitation"), {})}


@route("testers", "DELETE", r"/v1/betaGroups/(group-\d+)/relationships/betaTesters")
def remove_testers_from_group(fake, params, body, group):
    for item in body["data"]:
        fake.groups[group]["testers"].remove(item["id"])
    return None


@route("appstore", "GET", r"/v1/apps/app-1/appStoreVersions")
def store_versions(fake, params, body):
    resources, included = [], []
    for version in fake.versions:
        found, extra = fake.version_resource(version)
        resources.append(found)
        included += extra
    return fake.page("/v1/apps/app-1/appStoreVersions", params, resources, included)


@route("appstore", "GET", r"/v1/appStoreVersions/(version-\d+)")
def store_version(fake, params, body, version):
    found, included = fake.version_resource(version)
    return {"data": found, "included": included}


@route("appstore", "POST", r"/v1/appStoreVersions")
def create_store_version(fake, params, body):
    attributes = body["data"]["attributes"]
    if any(version["versionString"] == attributes["versionString"] for version in fake.versions.values()):
        raise Refusal(409, "The version already exists")
    version = fake.add_version(attributes["versionString"], "PREPARE_FOR_SUBMISSION")
    fake.versions[version]["releaseType"] = attributes["releaseType"]
    return {"data": fake.version_resource(version)[0]}


@route("appstore", "PATCH", r"/v1/appStoreVersions/(version-\d+)")
def change_store_version(fake, params, body, version):
    found = fake.versions[version]
    for key, value in (body["data"].get("attributes") or {}).items():
        found[key] = value
    if "relationships" in body["data"]:
        chosen = body["data"]["relationships"]["build"]["data"]
        found["build"] = chosen["id"] if chosen else None
    return {"data": fake.version_resource(version)[0]}


@route("appstore", "GET", r"/v1/appStoreVersions/(version-\d+)/appStoreVersionLocalizations")
def store_localizations(fake, params, body, version):
    return fake.page(f"/v1/appStoreVersions/{version}/appStoreVersionLocalizations", params, [
        resource("appStoreVersionLocalizations", identifier, dict(value))
        for identifier, value in fake.versions[version]["localizations"].items()])


@route("appstore", "PATCH", r"/v1/appStoreVersionLocalizations/(localization-\d+)")
def change_store_localization(fake, params, body, localization):
    if len(fake.versions) == 1:
        raise Refusal(409, "whatsNew can't be edited for the first version of the app")
    for version in fake.versions.values():
        if localization in version["localizations"]:
            version["localizations"][localization]["whatsNew"] = body["data"]["attributes"]["whatsNew"]
    return {"data": body["data"]}


@route("appstore", "GET", r"/v1/apps/app-1/reviewSubmissions")
def reviews(fake, params, body):
    states = params["filter[state]"].split(",")
    return fake.page("/v1/apps/app-1/reviewSubmissions", params, [
        resource("reviewSubmissions", review, {"state": value["state"], "platform": "IOS"})
        for review, value in fake.reviews.items() if value["state"] in states])


@route("appstore", "GET", r"/v1/reviewSubmissions/(review-\d+)")
def review(fake, params, body, review):
    return {"data": resource("reviewSubmissions", review, {"state": fake.reviews[review]["state"]})}


@route("appstore", "GET", r"/v1/reviewSubmissions/(review-\d+)/items")
def review_items(fake, params, body, review):
    return fake.page(f"/v1/reviewSubmissions/{review}/items", params, [
        resource("reviewSubmissionItems", f"item-{version}", {}, {"appStoreVersion": link("appStoreVersions",
                                                                                         version)})
        for version in fake.reviews[review]["items"]])


@route("appstore", "POST", r"/v1/reviewSubmissions")
def create_review(fake, params, body):
    review = fake.add_review("READY_FOR_REVIEW", [])
    return {"data": resource("reviewSubmissions", review, {"state": "READY_FOR_REVIEW"})}


@route("appstore", "POST", r"/v1/reviewSubmissionItems")
def add_review_item(fake, params, body):
    relationships = body["data"]["relationships"]
    version = relationships["appStoreVersion"]["data"]["id"]
    fake.reviews[relationships["reviewSubmission"]["data"]["id"]]["items"].append(version)
    found = fake.versions[version]
    first = len(fake.versions) == 1
    if found["build"] and (first or all(item["whatsNew"] for item in found["localizations"].values())):
        found["appVersionState"] = "READY_FOR_REVIEW"
    return {"data": resource("reviewSubmissionItems", f"item-{version}", {})}


@route("appstore", "PATCH", r"/v1/reviewSubmissions/(review-\d+)")
def change_review(fake, params, body, review):
    attributes = body["data"]["attributes"]
    found = fake.reviews[review]
    if attributes.get("submitted"):
        found["state"] = "WAITING_FOR_REVIEW"
        for version in found["items"]:
            fake.versions[version]["appVersionState"] = fake.review_state
    if attributes.get("canceled"):
        found["state"] = "COMPLETE"
        for version in found["items"]:
            fake.versions[version]["appVersionState"] = "DEVELOPER_REJECTED"
    return {"data": resource("reviewSubmissions", review, {"state": found["state"]})}
