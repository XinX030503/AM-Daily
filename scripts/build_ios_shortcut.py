"""Build the public AM-Daily shortcut. Sign the output with Apple's macOS CLI."""

import argparse
import plistlib
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

TOKEN_PLACEHOLDER = "PASTE_YOUR_GITHUB_PAT_HERE"


def action_id(name):
    return str(uuid5(NAMESPACE_URL, f"https://github.com/XinX030503/AM-Daily/shortcut/{name}")).upper()


def action(identifier, **params):
    return {
        "WFWorkflowActionIdentifier": f"is.workflow.actions.{identifier}",
        "WFWorkflowActionParameters": params,
    }


def output(name, label):
    return {"Type": "ActionOutput", "OutputUUID": action_id(name), "OutputName": label}


def serialized(kind, value):
    return {"WFSerializationType": kind, "Value": value}


def text(value, attachment=None):
    fields = {"string": value if attachment is None else f"{value}\ufffc"}
    if attachment is not None:
        offset = len(value.encode("utf-16-le")) // 2
        fields["attachmentsByRange"] = {f"{{{offset}, 1}}": attachment}
    return serialized("WFTextTokenString", fields)


def dictionary(*items):
    return serialized("WFDictionaryFieldValue", {"WFDictionaryFieldValueItems": list(items)})


def field(key, value):
    if type(value) is bool:
        kind, value = 4, serialized("WFNumberSubstitutableState", value)
    elif value.get("WFSerializationType") == "WFDictionaryFieldValue":
        kind, value = 1, serialized("WFDictionaryFieldValue", value)
    else:
        kind = 0
    return {"WFKey": text(key), "WFItemType": kind, "WFValue": value}


def build_shortcut():
    repo = output("repository", "Repository")
    branch = output("branch", "Default branch")
    token = output("token", "GitHub token")
    response = output("dispatch", "GitHub response")
    run = output("run-id", "Dictionary Value")
    group = action_id("if")

    # Keep the destination hostname fixed. Only OWNER/REPO is configurable.
    url = text("https://api.github.com/repos/", repo)
    url["Value"]["string"] += "/actions/workflows/daily_dj.yml/dispatches"
    actions = [
        action(
            "gettext", WFTextActionText="OWNER/REPO", UUID=action_id("repository"),
            CustomOutputName="Repository",
        ),
        action(
            "gettext", WFTextActionText="main", UUID=action_id("branch"),
            CustomOutputName="Default branch",
        ),
        action(
            "gettext", WFTextActionText=TOKEN_PLACEHOLDER,
            UUID=action_id("token"), CustomOutputName="GitHub token",
        ),
        action(
            "downloadurl",
            WFURL=url,
            WFHTTPMethod="POST",
            WFHTTPBodyType="JSON",
            WFHTTPHeaders=dictionary(
                field("Authorization", text("Bearer ", token)),
                field("Accept", text("application/vnd.github+json")),
                field("X-GitHub-Api-Version", text("2026-03-10")),
            ),
            WFJSONValues=dictionary(
                field("ref", text("", branch)),
                field("inputs", dictionary(field("dry_run", False), field("force", True))),
            ),
            ShowHeaders=False,
            UUID=action_id("dispatch"),
            CustomOutputName="GitHub response",
        ),
        action(
            "getvalueforkey", WFInput=serialized("WFTextTokenAttachment", response),
            WFGetDictionaryValueType="Value", WFDictionaryKey="workflow_run_id",
            UUID=action_id("run-id"),
        ),
        action(
            "conditional", WFInput={"Type": "Variable", "Variable": serialized("WFTextTokenAttachment", run)},
            WFCondition=100, GroupingIdentifier=group, WFControlFlowMode=0,
        ),
        action(
            "notification",
            WFNotificationActionBody="已提交 AM 日推刷新。运行完成后，请在 Apple Music 查看日推歌单。"
            "\nAM-Daily refresh submitted. Check Apple Music after the run finishes.",
        ),
        action("conditional", GroupingIdentifier=group, WFControlFlowMode=1),
        action(
            "alert",
            WFAlertActionMessage="未收到运行 ID。请到私有仓库的 Actions 检查。"
            "\nNo run ID returned. Check Actions in your private repository.",
        ),
        action("conditional", GroupingIdentifier=group, WFControlFlowMode=2, UUID=action_id("end")),
    ]
    questions = [
        (0, "私有仓库 / Private repository (OWNER/REPO)", "OWNER/REPO"),
        (1, "默认分支 / Default branch (e.g. main or rotation)", "main"),
    ]
    return {
        "WFWorkflowActions": actions,
        "WFWorkflowImportQuestions": [
            {
                "ActionIndex": index,
                "Category": "Parameter",
                "DefaultValue": default,
                "ParameterKey": "WFTextActionText",
                "Text": prompt,
            }
            for index, prompt, default in questions
        ],
        "WFWorkflowClientVersion": "5206.0.6.502",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowIcon": {"WFWorkflowIconStartColor": -2873601, "WFWorkflowIconGlyphNumber": 61440},
        "WFWorkflowInputContentItemClasses": [],
        "WFWorkflowOutputContentItemClasses": [],
        "WFWorkflowTypes": ["WFWorkflowTypeShowInSearch"],
        "WFWorkflowHasShortcutInputVariables": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(plistlib.dumps(build_shortcut(), fmt=plistlib.FMT_BINARY))


if __name__ == "__main__":
    main()
