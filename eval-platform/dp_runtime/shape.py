class EngineError(RuntimeError):
    pass

def validate_shape(value, schema, path="result"):
    """Strict fallback for the limited, closed schemas used by these roles."""
    if 'anyOf' in schema:
        for branch in schema['anyOf']:
            try:
                validate_shape(value, branch, path)
                break
            except EngineError:
                pass
        else:
            raise EngineError(path + ' 不符合任何允许的结构')
    kinds = schema.get("type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    checks = {"null": value is None, "string": isinstance(value, str), "boolean": type(value) is bool,
              "integer": type(value) is int, "number": type(value) in (int, float),
              "object": isinstance(value, dict), "array": isinstance(value, list)}
    if kinds and not any(checks.get(kind, False) for kind in kinds):
        raise EngineError(path + " 字段类型不符合契约，要求 " + '/'.join(kinds))
    if "enum" in schema and value not in schema["enum"]:
        raise EngineError(path + " 枚举值不符合契约")
    if isinstance(value, str):
        if len(value) < schema.get('minLength', 0) or len(value) > schema.get('maxLength', float('inf')):
            raise EngineError(path + ' 文本长度不符合契约')
    if type(value) in (int, float):
        if value < schema.get('minimum', float('-inf')) or value > schema.get('maximum', float('inf')):
            raise EngineError(path + ' 数值范围不符合契约')
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0) or len(value) > schema.get('maxItems', float('inf')):
            raise EngineError(path + ' 数组长度不符合契约')
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        missing = [key for key in schema.get("required", []) if key not in value]
        if missing:
            raise EngineError(path + " 缺少必要字段：" + ', '.join(missing))
        extra = set(value) - set(properties)
        if schema.get("additionalProperties") is False and extra:
            raise EngineError(path + " 含未定义字段：" + ', '.join(sorted(extra)))
        for key, item in value.items():
            if key in properties:
                validate_shape(item, properties[key], path + "." + key)
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            validate_shape(item, schema["items"], path + "[" + str(index) + "]")
