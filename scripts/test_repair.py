import re, json

def repair_json_string(s: str) -> str:
    s = re.sub(r',\s*([}\]])', r'\1', s)
    try:
        json.loads(s)
        return s
    except Exception:
        pass
    out, stack = [], []
    in_str, esc = False, False
    for ch in s:
        if esc:
            out.append(ch); esc = False; continue
        if ch == '\\':
            out.append(ch)
            if in_str: esc = True
            continue
        if ch == '"':
            in_str = not in_str; out.append(ch); continue
        if in_str:
            out.append(ch); continue
        if ch == '{' or ch == '[':
            stack.append(ch); out.append(ch)
        elif ch == '}':
            if stack and stack[-1] == '[':
                stack.pop(); out.append(']')
            else:
                if stack and stack[-1] == '{': stack.pop()
                out.append('}')
        elif ch == ']':
            if stack and stack[-1] == '{':
                stack.pop(); out.append('}')
            else:
                if stack and stack[-1] == '[': stack.pop()
                out.append(']')
        else:
            out.append(ch)
    while stack:
        op = stack.pop()
        out.append('}' if op == '{' else ']')
    return ''.join(out)

broken = '''{
  "steps": [
    {
      "postconditions": [
        {"type": "result_shape"}
      }
    }
  ]
}'''

rep = repair_json_string(broken)
print("Repaired JSON:\n", rep)
data = json.loads(rep)
print("Parsed successfully! steps count:", len(data["steps"]))
