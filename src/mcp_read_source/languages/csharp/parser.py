"""C# facts: types, methods, raw calls, DI registrations and entry attributes (tree-sitter).

Pure functions, safe to run in worker processes.
"""
from __future__ import annotations

import bisect
import re
from typing import Any

import tree_sitter_c_sharp
from tree_sitter import Language, Node, Parser, Query, QueryCursor


HTTP_ATTRIBUTES = {
    "httpget": "GET", "httppost": "POST", "httpput": "PUT", "httpdelete": "DELETE",
    "httppatch": "PATCH", "httphead": "HEAD", "httpoptions": "OPTIONS",
}
REGISTRATION_KINDS = {
    "addscoped": "scoped", "addtransient": "transient", "addsingleton": "singleton",
    "tryaddscoped": "scoped", "tryaddtransient": "transient", "tryaddsingleton": "singleton",
    "addgrpcclient": "grpc_client",
}
MAP_VERBS = {"mapget": "GET", "mappost": "POST", "mapput": "PUT", "mapdelete": "DELETE", "mappatch": "PATCH"}
TYPE_KINDS = {
    "class_declaration": "class", "interface_declaration": "interface", "struct_declaration": "struct",
    "record_declaration": "record", "record_struct_declaration": "record", "enum_declaration": "enum",
}
HTTP_CALLS = {name: verb for verb, names in {
    "GET": "GetAsync GetStringAsync GetStreamAsync GetByteArrayAsync GetFromJsonAsync GetFromJsonAsAsyncEnumerable",
    "POST": "PostAsync PostAsJsonAsync", "PUT": "PutAsync PutAsJsonAsync", "PATCH": "PatchAsync PatchAsJsonAsync",
    "DELETE": "DeleteAsync DeleteFromJsonAsync",
}.items() for name in names.split()}
# Messaging is recognised by its shape, not by library: a sending verb with a typed message on one side, a class that
# implements a generic interface and takes that message on the other.
_SEND = re.compile(r"(Publish|Send|Produce|Enqueue|Dispatch|Raise|Emit|Request|GetResponse|Schedule)([A-Z]\w*)?")
_CONSUMER_NAME = re.compile(r"Consum|Handle|Subscri|Listen|Receiv|StartedBy")
HANDLER_BASES = ("IRequestHandler", "INotificationHandler", "IStreamRequestHandler")
MAX_RECEIVER = 120
MAX_SIGNATURE = 300

_LANGUAGE = Language(tree_sitter_c_sharp.language())
_CALL_QUERY = Query(_LANGUAGE, "(invocation_expression) @call")
_NEW_QUERY = Query(_LANGUAGE, """
(object_creation_expression) @new
(implicit_object_creation_expression) @new
(constructor_initializer) @new
""")
_REF_QUERY = Query(_LANGUAGE, "(member_access_expression) @ref (member_binding_expression) @ref (identifier) @ref")
# Where a bare identifier is a value (a property read or a method group), not a declaration or a type.
_VALUE_PARENTS = {
    "argument", "assignment_expression", "return_statement", "arrow_expression_clause", "binary_expression",
    "interpolation", "if_statement", "while_statement", "prefix_unary_expression", "conditional_expression",
    "parenthesized_expression", "await_expression", "variable_declarator", "foreach_statement", "cast_expression",
    "lambda_expression", "switch_statement", "switch_expression", "is_pattern_expression", "element_access_expression",
    "conditional_access_expression", "member_access_expression", "initializer_expression",
}
_STRING_QUERY = Query(_LANGUAGE, """
(variable_declarator name: (identifier) @name
  [(string_literal) (verbatim_string_literal) (interpolated_string_expression) (binary_expression)] @value)
""")
_LOCAL_QUERY = Query(_LANGUAGE, """
(local_declaration_statement (variable_declaration type: (_) @type (variable_declarator name: (identifier) @name)))
(foreach_statement type: (_) @type left: (identifier) @name)
(variable_declarator name: (identifier) @name (object_creation_expression type: (_) @type))
""")
_parser: Parser | None = None


def parse_csharp(data: bytes) -> dict[str, Any]:
    global _parser
    if _parser is None:
        _parser = Parser(_LANGUAGE)
    tree = _parser.parse(data)
    facts: dict[str, Any] = {
        "lang": "cs", "line_count": data.count(b"\n") + (0 if data.endswith(b"\n") else 1),
        "usings": [], "types": [], "registrations": [],
    }
    methods: list[dict[str, Any]] = []
    _collect_declarations(tree.root_node, "", None, facts, methods)
    _collect_bodies(tree.root_node, facts, methods)
    _mark_entries(facts)
    return facts


def _mark_entries(facts: dict[str, Any]) -> None:
    """Entry points per method: HTTP actions, MediatR `Handle`, gRPC overrides of `<Service>Base`.

    A gRPC entry is only a candidate here; whether a proto service of that name exists is checked at query time.
    """
    for record in facts["types"]:
        handler_args = [args for base, args in record["bases"] if base in HANDLER_BASES]
        services = [base[:-4] for base, _ in record["bases"] if base.endswith("Base")]
        for method in record["methods"]:
            entries = [("http", None)] if method["http"] else []
            if method["name"] == "Handle":
                entries += [("mediatr", args) for args in handler_args]
            if method["override"]:
                entries += [("grpc", service) for service in services]
            entries += _message_entries(record, method)
            method["entries"] = entries


def _message_entries(record: dict, method: dict) -> list[tuple[str, str]]:
    """`message` when the interface is named like a consumer; `message?` when only the shape fits (one method that takes
    the type and returns nothing), which counts only if something sends that type (checked at query time)."""
    takes = method.pop("_takes", ())
    if record["kind"] == "interface" or method["kind"] != "method":
        return []
    entries = []
    for base, args in record["bases"]:
        message = args.split(",")[0]
        if not re.match(r"I[A-Z]", base) or base in HANDLER_BASES or not message or message not in takes:
            continue
        if _CONSUMER_NAME.search(base):
            entries.append(("message", message))
        elif method["signature"].partition("(")[0].split()[-2:-1] in (["void"], ["Task"], ["ValueTask"]) \
                and sum(message in re.findall(r"\w+", m["signature"].partition("(")[2]) for m in record["methods"]) == 1:
            entries.append(("message?", message))
    return entries


def _collect_declarations(node: Node, namespace: str, owner: dict | None, facts: dict, methods: list) -> None:
    for child in node.named_children:
        kind = child.type
        if kind == "using_directive":
            name = child.named_children[-1] if child.named_children else None
            if name is not None and name.type in ("identifier", "qualified_name"):
                facts["usings"].append(_text(name))
        elif kind == "file_scoped_namespace_declaration":
            namespace = _text(child.child_by_field_name("name"))
        elif kind == "namespace_declaration":
            nested = _text(child.child_by_field_name("name"))
            body = child.child_by_field_name("body")
            if body is not None:
                _collect_declarations(body, f"{namespace}.{nested}" if namespace else nested, None, facts, methods)
        elif kind in TYPE_KINDS:
            _collect_type(child, namespace, facts, methods)
        elif owner is not None and kind in ("method_declaration", "constructor_declaration", "property_declaration"):
            _collect_member(child, owner, methods)
        elif owner is not None and kind == "field_declaration":
            declaration = next((c for c in child.named_children if c.type == "variable_declaration"), None)
            if declaration is not None:
                type_name, type_args = _type_name(declaration.child_by_field_name("type"))
                for declarator in declaration.named_children:
                    if declarator.type == "variable_declarator":
                        owner["members"].append([_text(declarator.child_by_field_name("name")), type_name, type_args])


def _collect_type(node: Node, namespace: str, facts: dict, methods: list) -> None:
    attributes = _attributes(node)
    record = {
        "name": _text(node.child_by_field_name("name")), "namespace": namespace, "kind": TYPE_KINDS[node.type],
        "start": node.start_point[0] + 1, "end": node.end_point[0] + 1,
        "route": attributes.get("route"), "bases": [], "members": [], "methods": [],
    }
    for child in node.named_children:
        if child.type == "base_list":
            for base in child.named_children:
                target = base.named_children[0] if base.type == "primary_constructor_base_type" and base.named_children else base
                record["bases"].append(list(_type_name(target)))
        elif child.type == "parameter_list":
            for name, type_name, type_args, *_ in _parameters(child):
                record["members"].append([name, type_name, type_args])
    facts["types"].append(record)
    body = node.child_by_field_name("body")
    if body is not None and record["kind"] != "enum":
        _collect_declarations(body, namespace, record, facts, methods)


def _collect_member(node: Node, owner: dict, methods: list) -> None:
    kind = node.type
    attributes = _attributes(node)
    name = _text(node.child_by_field_name("name"))
    if kind == "property_declaration":
        type_name, type_args = _type_name(node.child_by_field_name("type"))
        owner["members"].append([name, type_name, type_args])
        accessors = node.child_by_field_name("accessors")
        has_body = node.child_by_field_name("value") is not None and node.child_by_field_name("value").type == "arrow_expression_clause"
        if accessors is not None:
            has_body = has_body or any(
                body.type in ("block", "arrow_expression_clause")
                for accessor in accessors.named_children for body in accessor.named_children
            )
        if not has_body:
            return
        params, method_kind = [], "property"
    else:
        params_node = node.child_by_field_name("parameters")
        params = _parameters(params_node) if params_node is not None else []
        method_kind = "constructor" if kind == "constructor_declaration" else "method"
        if kind == "constructor_declaration":
            for param_name, type_name, type_args, *_ in params:
                owner["members"].append([param_name, type_name, type_args])
    modifiers = {_text(c) for c in node.named_children if c.type == "modifier"}
    method = {
        "name": name, "kind": method_kind,
        "params": len(params), "required": sum(1 for p in params if p[3]),
        "variadic": int(any(p[4] for p in params)), "extension": int(bool(params) and params[0][5]),
        "override": int("override" in modifiers), "signature": _signature(node),
        "start": node.start_point[0] + 1, "end": node.end_point[0] + 1,
        "http": attributes.get("http"), "route": attributes.get("http_route") or attributes.get("route"),
        "locals": {p[0]: p[1] for p in params if p[1]}, "calls": [],
        "_takes": {name for p in params for name in (p[1], *p[2].split(","))},
        "_range": (node.start_byte, node.end_byte),
    }
    if method["http"] is None and attributes.get("route") is not None:
        method["http"] = "ANY"
    owner["methods"].append(method)
    methods.append(method)


def _collect_bodies(root: Node, facts: dict, methods: list) -> None:
    methods.sort(key=lambda item: item["_range"][0])
    starts = [item["_range"][0] for item in methods]
    calls = [(node, _call(node)) for node in QueryCursor(_CALL_QUERY).captures(root).get("call", [])]
    for node, call in calls:
        if call is None:
            continue
        lowered = call[1].casefold()
        if lowered in REGISTRATION_KINDS or lowered in MAP_VERBS:
            synthetic = _registration(node, lowered, call[2], facts)
            if synthetic is not None:
                index = bisect.bisect_right(starts, synthetic["_range"][0])
                starts.insert(index, synthetic["_range"][0])
                methods.insert(index, synthetic)
    for _pattern, match in QueryCursor(_LOCAL_QUERY).matches(root):
        type_name, _ = _type_name(match["type"][0])
        for name_node in match["name"]:
            owner = _owner(methods, starts, name_node.start_byte)
            if owner is not None and type_name and type_name != "var":
                owner["locals"].setdefault(_text(name_node), type_name)
    strings: dict[tuple[int | None, str], Node] = {}  # text of locals (per method) and of fields of the file
    for _pattern, match in QueryCursor(_STRING_QUERY).matches(root):
        owner = _owner(methods, starts, match["name"][0].start_byte)
        strings.setdefault((id(owner) if owner else None, _text(match["name"][0])), match["value"][0])
    for node, call in calls:
        owner = _owner(methods, starts, node.start_byte)
        if call is None or owner is None:
            continue
        receiver, name, arguments = call
        args = [a for a in arguments.named_children if a.type == "argument"] if arguments is not None else []
        receiver_type = owner["locals"].get(receiver, "") if receiver and "." not in receiver else ""
        argument_type, detail = _argument_type(args, owner), ""
        if name in HTTP_CALLS and args:
            detail = f"http {HTTP_CALLS[name]} {_url_path(args[0], owner, strings)}"
        elif _SEND.fullmatch(name) and argument_type != "HttpRequestMessage":
            argument_type = argument_type or _generic_argument(node)
            detail = "message"
        owner["calls"].append([
            node.start_point[0] + 1, receiver, receiver_type, name, len(args), argument_type, "call", detail,
        ])
    for node in QueryCursor(_NEW_QUERY).captures(root).get("new", []):
        owner = _owner(methods, starts, node.start_byte)
        if owner is not None and (creation := _creation(node, owner, strings)) is not None:
            owner["calls"].append(creation)
    _collect_references(root, methods, starts)
    for method in methods:
        method["calls"].sort(key=lambda call: call[0])
        method.pop("_range", None)
        method.pop("locals", None)


def _creation(node: Node, owner: dict, strings: dict) -> list | None:
    """`new X(...)`, a target-typed `new(...)` in a typed declaration, or `: base(...)`, as a call fact of kind `new`."""
    arguments = node.child_by_field_name("arguments") or next(
        (c for c in node.named_children if c.type == "argument_list"), None)
    args = [a for a in arguments.named_children if a.type == "argument"] if arguments is not None else []
    receiver, name = "", ""
    if node.type == "constructor_initializer":
        receiver = "base" if any(c.type == "base" for c in node.children) else "this"
        name = owner["name"]
    elif node.type == "object_creation_expression":
        name = _type_name(node.child_by_field_name("type"))[0]
    elif node.parent is not None and node.parent.type == "variable_declarator" and node.parent.parent is not None:
        name = _type_name(node.parent.parent.child_by_field_name("type"))[0]
    if not name:
        return None
    return [node.start_point[0] + 1, receiver, "", name, len(args), _argument_type(args, owner), "new", _request(name, args, owner, strings)]


def _request(name: str, args: list[Node], owner: dict, strings: dict) -> str:
    """`new HttpRequestMessage(HttpMethod.Post, url)` as an outgoing request."""
    if name != "HttpRequestMessage" or len(args) < 2:
        return ""
    verb = re.fullmatch(r"HttpMethod\.(\w+)", _text(args[0]))
    return f"http {verb[1].upper() if verb else 'ANY'} {_url_path(args[1], owner, strings)}"


def _generic_argument(call: Node) -> str:
    """`T` of `Publish<T>(...)`."""
    function = call.child_by_field_name("function")
    name = function.child_by_field_name("name") if function.type == "member_access_expression" else function
    return _type_name(name)[1].split(",")[0] if name is not None and name.type == "generic_name" else ""


def _url_path(argument: Node, owner: dict, strings: dict) -> str:
    """The path of a URL written in the code, `{}` for each part only known at run time; `?` when nothing is known."""
    text = _written(argument.named_children[-1] if argument.named_children else None, owner, strings) or ""
    text = re.split(r"[?#]", re.sub(r"^(\w+://[^/]*|\{\})", "", text))[0]
    segments = ["{}" if "{}" in part else part for part in re.split(r"[/\s]+", text) if part]
    return "/".join(segments)[:200] if any(part != "{}" for part in segments) else "?"


def _written(node: Node | None, owner: dict, strings: dict, depth: int = 0) -> str | None:
    if node is None or depth > 20:
        return None
    if node.type == "interpolated_string_expression":
        return "".join("{}" if c.type == "interpolation" else _text(c) for c in node.named_children
                       if c.type in ("interpolation", "string_content"))
    if node.type == "binary_expression":
        sides = [_written(node.child_by_field_name(side), owner, strings, depth + 1) for side in ("left", "right")]
        return "".join("{}" if side is None else side for side in sides) if any(sides) else None
    if node.type == "identifier":
        name = _text(node)
        value = strings.get((id(owner), name)) or strings.get((None, name))
        return _written(value, owner, strings, depth + 1)
    if node.type == "object_creation_expression" and _type_name(node.child_by_field_name("type"))[0] == "Uri":
        arguments = node.child_by_field_name("arguments")
        first = next((a for a in arguments.named_children if a.type == "argument"), None) if arguments else None
        return _written(first.named_children[-1], owner, strings, depth + 1) if first and first.named_children else None
    return _string_value(node)


def _collect_references(root: Node, methods: list, starts: list) -> None:
    """Members used without calling them (`x.Total`, `Select(Helper.Map)`, `Changed += OnChanged`), once per method.

    Whether a name is a bodied property or a method is only known at query time, so every PascalCase use is kept.
    """
    seen: set[tuple[int, str, str]] = set()
    for node in QueryCursor(_REF_QUERY).captures(root).get("ref", []):
        parent = node.parent
        if parent is None:
            continue
        if node.type == "identifier":
            if parent.type not in _VALUE_PARENTS or not node.text[:1].isupper():
                continue
            if parent.type == "member_access_expression" and parent.child_by_field_name("name") == node:
                continue
            if parent.type in ("variable_declarator", "foreach_statement") and parent.named_children[-1] != node \
                    and parent.child_by_field_name("right") != node:
                continue
            if parent.type == "cast_expression" and parent.child_by_field_name("type") == node:
                continue
            receiver, name = "", _text(node)
        else:
            if parent.type == "invocation_expression" and parent.child_by_field_name("function") == node:
                continue
            name_node = node.child_by_field_name("name")
            if name_node is None or name_node.type != "identifier" or not name_node.text[:1].isupper():
                continue
            name = _text(name_node)
            if node.type == "member_access_expression":
                receiver = _receiver(node.child_by_field_name("expression"))
            else:
                if parent.type != "conditional_access_expression" or parent.parent is not None \
                        and parent.parent.type == "invocation_expression" \
                        and parent.parent.child_by_field_name("function") == parent:
                    continue
                receiver = _receiver(parent.child_by_field_name("condition"))
        if _inside_nameof(parent if node.type == "identifier" else node.parent):
            continue
        owner = _owner(methods, starts, node.start_byte)
        if owner is None or (receiver == "" and name in owner["locals"]) or (key := (id(owner), receiver, name)) in seen:
            continue
        seen.add(key)
        receiver_type = owner["locals"].get(receiver, "") if receiver and "." not in receiver else ""
        owner["calls"].append([node.start_point[0] + 1, receiver, receiver_type, name, -1, "", "ref", ""])


def _inside_nameof(argument: Node) -> bool:
    call = argument.parent.parent if argument.type == "argument" and argument.parent is not None else None
    return call is not None and call.type == "invocation_expression" \
        and _text(call.child_by_field_name("function")) == "nameof"


def _owner(methods: list, starts: list, position: int) -> dict | None:
    index = bisect.bisect_right(starts, position) - 1
    steps = 0
    while index >= 0 and steps < 64:
        start, end = methods[index]["_range"]
        if start <= position < end:
            return methods[index]
        index -= 1
        steps += 1
    return None


def _call(node: Node) -> tuple[str, str, Node | None] | None:
    function = node.child_by_field_name("function")
    arguments = node.child_by_field_name("arguments")
    if function is None:
        return None
    if function.type == "identifier":
        return "", _text(function), arguments
    if function.type == "generic_name":
        return "", _text(function.named_children[0]), arguments
    if function.type == "member_access_expression":
        name_node = function.child_by_field_name("name")
        expression = function.child_by_field_name("expression")
        name = _text(name_node.named_children[0]) if name_node.type == "generic_name" else _text(name_node)
        return _receiver(expression), name, arguments
    if function.type == "conditional_access_expression":
        binding = next((c for c in function.named_children if c.type == "member_binding_expression"), None)
        if binding is None:
            return None
        name_node = binding.child_by_field_name("name")
        name = _text(name_node.named_children[0]) if name_node.type == "generic_name" else _text(name_node)
        return _receiver(function.child_by_field_name("condition")), name, arguments
    return None


def _receiver(expression: Node | None) -> str:
    if expression is None:
        return ""
    if expression.type in ("this_expression", "this"):
        return "this"
    if expression.type in ("base_expression", "base"):
        return "base"
    if expression.type == "generic_name":
        return _text(expression.named_children[0])
    if expression.type == "alias_qualified_name":
        return _text(expression.child_by_field_name("name"))
    if expression.type in ("identifier", "member_access_expression", "qualified_name"):
        text = re.sub(r"\s+", "", _text(expression))
        if text.startswith("this."):
            text = text[5:]
        return text[:MAX_RECEIVER] if re.fullmatch(r"[\w.]+", text) else "?"
    return "?"


def _argument_type(args: list[Node], owner: dict) -> str:
    if not args:
        return ""
    value = args[0].named_children[-1] if args[0].named_children else None
    if value is None:
        return ""
    if value.type == "object_creation_expression":
        return _type_name(value.child_by_field_name("type"))[0]
    if value.type == "identifier":
        return owner["locals"].get(_text(value), "")
    return ""


def _registration(node: Node, lowered: str, arguments: Node | None, facts: dict) -> dict | None:
    function = node.child_by_field_name("function")
    name_node = function.child_by_field_name("name") if function.type == "member_access_expression" else function
    line = node.start_point[0] + 1
    if lowered in REGISTRATION_KINDS:
        types: list[str] = []
        if name_node is not None and name_node.type == "generic_name":
            type_args = next((c for c in name_node.named_children if c.type == "type_argument_list"), None)
            types = [_type_name(t)[0] for t in type_args.named_children] if type_args is not None else []
        elif arguments is not None:
            for argument in arguments.named_children:
                value = argument.named_children[-1] if argument.named_children else None
                if value is not None and value.type == "typeof_expression":
                    types.append(_type_name(value.child_by_field_name("type"))[0])
        if types:
            facts["registrations"].append([line, REGISTRATION_KINDS[lowered], types[0], types[-1], None])
        return None
    args = [a for a in arguments.named_children if a.type == "argument"] if arguments is not None else []
    route = _string_value(args[0].named_children[-1]) if args and args[0].named_children else None
    if route is None:
        return None
    verb = MAP_VERBS[lowered]
    facts["registrations"].append([line, f"map_{verb.lower()}", None, None, route])
    handler = args[1].named_children[-1] if len(args) > 1 and args[1].named_children else None
    method = {
        "name": f"{verb} {route}", "kind": "minimal_api", "params": 0, "required": 0, "variadic": 0,
        "extension": 0, "override": 0, "signature": f"{verb} {route}",
        "start": line, "end": node.end_point[0] + 1, "http": verb, "route": route, "locals": {}, "calls": [],
        "_range": (handler.start_byte, handler.end_byte) if handler is not None and handler.type == "lambda_expression"
        else (-2, -1),
    }
    if handler is not None and handler.type == "lambda_expression":
        lambda_params = handler.child_by_field_name("parameters")
        if lambda_params is not None and lambda_params.type == "parameter_list":
            method["locals"] = {p[0]: p[1] for p in _parameters(lambda_params) if p[1]}
    elif handler is not None:
        receiver = _receiver(handler)
        if receiver not in ("", "?"):
            head, _, tail = receiver.rpartition(".")
            method["calls"].append([line, head, "", tail or head, -1, "", "call", ""])
    container = next((t for t in facts["types"] if t["name"] == "MinimalApi" and t["kind"] == "minimal_api"), None)
    if container is None:
        container = {"name": "MinimalApi", "namespace": "", "kind": "minimal_api", "start": line, "end": line,
                     "route": None, "bases": [], "members": [], "methods": []}
        facts["types"].append(container)
    container["methods"].append(method)
    container["start"], container["end"] = min(container["start"], line), max(container["end"], method["end"])
    return method


def _attributes(node: Node) -> dict[str, str | None]:
    found: dict[str, str | None] = {}
    for attribute_list in node.named_children:
        if attribute_list.type != "attribute_list":
            continue
        for attribute in attribute_list.named_children:
            if attribute.type != "attribute":
                continue
            name = _type_name(attribute.child_by_field_name("name"))[0].casefold().removesuffix("attribute")
            arguments = next((c for c in attribute.named_children if c.type == "attribute_argument_list"), None)
            value = None
            if arguments is not None:
                for argument in arguments.named_children:
                    if argument.named_children and not any(c.type == "name_equals" for c in argument.named_children):
                        value = _string_value(argument.named_children[-1])
                        break
            if name == "route":
                found["route"] = value if value is not None else ""
            elif name in HTTP_ATTRIBUTES and "http" not in found:
                found["http"] = HTTP_ATTRIBUTES[name]
                found["http_route"] = value
    return found


def _parameters(node: Node) -> list[tuple[str, str, str, bool, bool, bool]]:
    result = []
    for parameter in node.named_children:
        if parameter.type != "parameter":
            continue
        type_name, type_args = _type_name(parameter.child_by_field_name("type"))
        tokens = {c.type for c in parameter.children}
        modifiers = {_text(c) for c in parameter.named_children if c.type == "modifier"}
        result.append((
            _text(parameter.child_by_field_name("name")), type_name, type_args,
            "=" not in tokens and "params" not in tokens and "params" not in modifiers,
            "params" in tokens or "params" in modifiers, "this" in modifiers,
        ))
    return result


def _signature(node: Node) -> str:
    start = next((c.start_byte for c in node.children if c.type != "attribute_list"), node.start_byte)
    end_node = node.child_by_field_name("parameters") or node.child_by_field_name("name")
    end = end_node.end_byte if end_node is not None else node.end_byte
    text = node.text[start - node.start_byte:end - node.start_byte].decode("utf-8", "replace")
    return re.sub(r"\s+", " ", text).strip()[:MAX_SIGNATURE]


def _type_name(node: Node | None) -> tuple[str, str]:
    if node is None:
        return "", ""
    kind = node.type
    if kind == "generic_name":
        args = next((c for c in node.named_children if c.type == "type_argument_list"), None)
        arg_names = ",".join(_type_name(c)[0] for c in args.named_children) if args is not None else ""
        return _text(node.named_children[0]), arg_names
    if kind == "qualified_name" or kind == "alias_qualified_name":
        return _type_name(node.child_by_field_name("name"))
    if kind in ("nullable_type", "array_type", "pointer_type", "ref_type", "scoped_type"):
        inner = node.child_by_field_name("type") or (node.named_children[0] if node.named_children else None)
        return _type_name(inner)
    if kind == "implicit_type":
        return "var", ""
    return _text(node), ""


def _string_value(node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "string_literal":
        return "".join(_text(c) for c in node.named_children if c.type == "string_literal_content")
    if node.type == "verbatim_string_literal":
        return _text(node)[2:-1]
    if node.type == "raw_string_literal":
        return _text(node).strip('"')
    return None


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node is not None else ""

