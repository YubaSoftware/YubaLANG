from .native import get_backend as _get_native_backend
from .runtime import Runtime
from .string_builtins import resolve
from .type_system import parse_type


_NATIVE = _get_native_backend()
_NATIVE_FALLBACK = _NATIVE.FALLBACK if _NATIVE is not None else None


def execute_collection_command(parts: list[str], runtime: Runtime) -> None:
    collection_type = parts[0]
    if len(parts) < 3:
        raise SyntaxError(f"Usage: {collection_type} <operation> <variable> [arguments]")
    action, name = parts[1], parts[2]
    variable = runtime.require_var(name)
    variable_type = variable["type"]
    if variable_type != collection_type and parse_type(variable_type).name != collection_type:
        raise TypeError(f"Variable '{name}' is not of type '{collection_type}'.")
    collection = variable["value"]

    if collection_type == "list" and action == "append" and len(parts) == 4:
        value = resolve(parts[3], runtime)
        if _NATIVE is not None:
            appended = _NATIVE.append_collection(runtime, collection, value)
            if appended is not _NATIVE_FALLBACK:
                return
        runtime.validate_container_mutation(
            collection,
            candidate_factory=lambda: [*collection, value],
            new_size=len(collection) + 1,
        )
        collection.append(value)
        return
    if collection_type == "list" and action == "set" and len(parts) == 5:
        index, value = int(parts[3]), resolve(parts[4], runtime)
        candidate = list(collection)
        candidate[index] = value
        runtime.validate_container_mutation(collection, candidate)
        collection[index] = value
        return
    if collection_type == "list" and action == "get" and len(parts) == 5:
        index, destination = int(parts[3]), parts[4]
        if _NATIVE is not None:
            item = _NATIVE.get_index(collection, index)
            if item is not _NATIVE_FALLBACK:
                runtime.assign_var(destination, item)
                return
        runtime.assign_var(destination, collection[index])
        return
    if collection_type == "list" and action == "len" and len(parts) == 4:
        runtime.assign_var(parts[3], len(collection))
        return
    if collection_type == "dict" and action == "set" and len(parts) == 5:
        key, value = resolve(parts[3], runtime), resolve(parts[4], runtime)
        runtime.validate_container_mutation(
            collection,
            candidate_factory=lambda: {**collection, key: value},
            new_size=len(collection) + (key not in collection),
        )
        collection[key] = value
        return
    if collection_type == "dict" and action == "get" and len(parts) == 5:
        key, destination = resolve(parts[3], runtime), parts[4]
        runtime.assign_var(destination, collection[key])
        return
    if collection_type == "set" and action in ("add", "remove") and len(parts) == 4:
        value = resolve(parts[3], runtime)
        if action == "add":
            runtime.validate_container_mutation(
                collection,
                candidate_factory=lambda: collection | {value},
                new_size=len(collection) + (value not in collection),
            )
            collection.add(value)
        else:
            collection.remove(value)
        return
    if collection_type == "tuple" and action == "get" and len(parts) == 5:
        index, destination = int(parts[3]), parts[4]
        if _NATIVE is not None:
            item = _NATIVE.get_index(collection, index)
            if item is not _NATIVE_FALLBACK:
                runtime.assign_var(destination, item)
                return
        runtime.assign_var(destination, collection[index])
        return
    raise SyntaxError(f"Invalid {collection_type} operation or arguments.")
