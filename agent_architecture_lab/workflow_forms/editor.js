"use strict";

let workflowFormFields = [];
let workflowFormInputs = [];
let workflowFormVersion = 0;
let workflowFormConfigured = false;
let workflowFormLoading = false;

function workflowFormSetStatus(message, kind = "") {
  const status = document.getElementById("workflow-form-status");
  status.textContent = message;
  status.className = "status" + (kind ? " " + kind : "");
}

function workflowFormInputDefinitions(currentWorkflow) {
  const parameters = currentWorkflow.parameters || {};
  let names = Object.keys(parameters);
  if (!names.length) {
    const found = new Set();
    for (const step of currentWorkflow.steps || []) {
      for (const value of Object.values(step)) {
        if (typeof value !== "string") continue;
        for (const match of value.matchAll(/\{\{\s*input\.([A-Za-z][A-Za-z0-9_-]*)\s*\}\}/g)) found.add(match[1]);
      }
    }
    const nodeIds = new Set((currentWorkflow.nodes || []).map(node => node.id));
    for (const node of currentWorkflow.nodes || []) {
      if (node.type !== "list_iteration" || typeof node.items !== "string") continue;
      const rootInput = node.items.split(".", 1)[0];
      if (!nodeIds.has(rootInput)) found.add(rootInput);
    }
    names = [...found];
  }
  return names.map(name => {
    const parameter = parameters[name] || {};
    return {
      name,
      type: parameter.type || "string",
      required: parameter.required ?? !Object.hasOwn(parameter, "default"),
      description: parameter.description || "",
      ...(Object.hasOwn(parameter, "default") ? {default: parameter.default} : {})
    };
  });
}

function workflowFormDefaults(inputs, existing = []) {
  const previous = new Map(existing.map(field => [field.input, field]));
  return inputs.map(input => {
    const saved = previous.get(input.name);
    const type = input.type === "number" || input.type === "integer" ? "number"
      : input.type === "boolean" ? "select" : "text";
    if (saved) {
      const compatible = input.type === "boolean" ? saved.type === "select"
        : input.type === "number" || input.type === "integer" ? saved.type === "number"
          : saved.type === "text" || saved.type === "textarea" || saved.type === "select";
      if (compatible) return {...saved};
      const adjusted = {...saved, type};
      delete adjusted.default;
      if (type === "select") adjusted.options = ["true", "false"];
      else delete adjusted.options;
      return adjusted;
    }
    const field = {
      input: input.name,
      type,
      label: input.name,
      description: input.description,
      ...(Object.hasOwn(input, "default") ? {default: input.default} : {})
    };
    if (input.type === "boolean") field.options = ["true", "false"];
    return field;
  });
}

function workflowFormLabel(text, control, className = "") {
  const label = document.createElement("label");
  if (className) label.className = className;
  label.append(document.createTextNode(text), control);
  return label;
}

function renderWorkflowFormEditor() {
  const target = document.getElementById("workflow-form-list");
  const open = document.getElementById("open-run-form");
  if (!target || !workflow) return;
  workflowFormInputs = workflowFormInputDefinitions(workflow);
  workflowFormFields = workflowFormDefaults(workflowFormInputs, workflowFormFields);
  target.replaceChildren();
  open.hidden = !sourceWorkflow || !workflowFormConfigured || !workflowFormFields.length;
  if (!workflowFormInputs.length) {
    target.textContent = "此工作流没有可填写的输入。请先为步骤配置 {{input.名称}}，或添加工作流输入参数。";
    document.getElementById("save-workflow-form").disabled = !sourceWorkflow || workflowFormLoading;
    document.getElementById("preview-workflow-form").disabled = true;
    return;
  }
  document.getElementById("save-workflow-form").disabled = workflowFormLoading;
  document.getElementById("preview-workflow-form").disabled = false;
  for (const field of workflowFormFields) {
    const inputInfo = workflowFormInputs.find(input => input.name === field.input);
    const row = document.createElement("div");
    row.className = "workflow-form-row";

    const name = document.createElement("input");
    name.value = field.label || "";
    name.placeholder = "例如：文章标题";
    name.oninput = () => { field.label = name.value; };
    row.append(workflowFormLabel("表单字段名称", name));

    const type = document.createElement("select");
    const supportedTypes = inputInfo?.type === "boolean" ? ["select"]
      : inputInfo?.type === "number" || inputInfo?.type === "integer" ? ["number"]
      : ["text", "textarea", "select"];
    const typeLabels = {text: "单行文本", textarea: "多行文本", number: "数字", select: "单选"};
    for (const value of supportedTypes) {
      const label = typeLabels[value];
      type.add(new Option(label, value));
    }
    type.value = field.type;
    type.onchange = () => {
      field.type = type.value;
      delete field.default;
      if (field.type !== "select") delete field.options;
      if (field.type === "select" && !Array.isArray(field.options)) field.options = [];
      renderWorkflowFormEditor();
    };
    row.append(workflowFormLabel("填写方式", type));

    const description = document.createElement("input");
    description.value = field.description || "";
    description.placeholder = "填写时显示的说明";
    description.oninput = () => { field.description = description.value; };
    row.append(workflowFormLabel("填写说明", description, "wide"));

    const value = document.createElement(field.type === "select" ? "select"
      : field.type === "textarea" ? "textarea" : "input");
    if (field.type === "textarea") value.rows = 4;
    if (field.type === "select") {
      value.add(new Option("不设置默认值", ""));
      for (const option of field.options || []) value.add(new Option(option, option));
    } else if (field.type === "number") {
      value.type = "number";
      value.step = workflowFormInputs.find(input => input.name === field.input)?.type === "integer" ? "1" : "any";
    }
    value.value = field.default ?? "";
    value.onchange = () => {
      if (value.value === "") delete field.default;
      else if (field.type === "number") field.default = Number(value.value);
      else field.default = inputInfo?.type === "boolean" ? value.value === "true" : value.value;
    };
    row.append(workflowFormLabel("默认值", value));

    if (field.type === "select") {
      const options = document.createElement("textarea");
      options.value = (field.options || []).join("\n");
      options.placeholder = "每行填写一个选项";
      options.oninput = () => {
        field.options = options.value.split(/\r?\n/).map(item => item.trim()).filter(Boolean);
        const selected = field.default;
        value.replaceChildren(new Option("不设置默认值", ""),
          ...field.options.map(option => new Option(option, option)));
        value.value = field.options.includes(selected) ? selected : "";
        if (!value.value) delete field.default;
      };
      row.append(workflowFormLabel("可选项", options, "wide"));
    }
    row.append(workflowFormLabel("对应的工作流输入", document.createTextNode(field.input)));
    target.append(row);
  }
}

function workflowFormBuildForm(target, {preview = false} = {}) {
  target.replaceChildren();
  const form = document.createElement("form");
  const inputs = new Map(workflowFormInputs.map(input => [input.name, input]));
  for (const field of workflowFormFields) {
    const inputInfo = inputs.get(field.input);
    if (!inputInfo) continue;
    let control;
    if (field.type === "select") {
      control = document.createElement("select");
      control.add(new Option("请选择", ""));
      for (const option of field.options || []) control.add(new Option(option, option));
    } else {
      control = document.createElement(field.type === "textarea" ? "textarea" : "input");
      if (field.type !== "textarea") {
        control.type = field.type === "number" ? "number" : "text";
        if (field.type === "number") control.step = inputInfo.type === "integer" ? "1" : "any";
      } else {
        control.rows = 8;
      }
    }
    control.name = field.input;
    control.required = inputInfo.required;
    control.value = field.default ?? "";
    control.oninvalid = () => {
      const message = control.validity.valueMissing ? `请填写“${field.label || "此项"}”。`
        : control.validity.stepMismatch ? `“${field.label || "此项"}”必须填写整数。`
          : `请检查“${field.label || "此项"}”的填写内容。`;
      control.setCustomValidity(message);
    };
    control.oninput = () => control.setCustomValidity("");
    control.onchange = () => control.setCustomValidity("");
    const label = workflowFormLabel(field.label || "请填写", control);
    label.append(document.createElement("small"));
    label.lastElementChild.textContent = field.description || "";
    label.lastElementChild.className = "muted";
    form.append(label);
  }
  const message = document.createElement("p");
  message.setAttribute("role", "alert");
  form.append(message);
  const submit = document.createElement("button");
  submit.type = "submit";
  submit.className = "primary";
  submit.textContent = preview ? "填写并运行" : "运行工作流";
  form.append(submit);
  form.onsubmit = async event => {
    event.preventDefault();
    message.textContent = "";
    if (!form.reportValidity()) return;
    const values = {};
    try {
      for (const field of workflowFormFields) {
        const control = form.elements.namedItem(field.input);
        if (!control || control.value === "") continue;
        if (field.type === "number") {
          const value = Number(control.value);
          if (!Number.isFinite(value)) throw new Error("请为数字字段填写有效数字。");
          values[field.input] = value;
        } else {
          values[field.input] = control.value;
        }
      }
      submit.disabled = true;
      const name = await workflowFormPersist();
      const response = await fetch(`/api/workflow-forms/${encodeURIComponent(name)}/runs`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({inputs: values})
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "无法启动工作流。");
      window.location.assign(result.result_url);
    } catch (error) {
      message.textContent = error.message;
      submit.disabled = false;
    }
  };
  target.append(form);
}

async function workflowFormPersist() {
  const name = document.getElementById("save-name").value.trim();
  if (!name) throw new Error("请先为工作流填写保存名称。");
  const saved = await fetch("/api/workflows", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({name, workflow})
  });
  const savedBody = await saved.json();
  if (!saved.ok) throw new Error(savedBody.error || "无法保存工作流。");
  const formResponse = await fetch(`/api/workflow-forms/${encodeURIComponent(name)}`, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({fields: workflowFormFields})
  });
  const formBody = await formResponse.json();
  if (!formResponse.ok) throw new Error(formBody.error || "无法保存运行表单。");
  sourceWorkflow = name;
  workflowFormConfigured = workflowFormFields.length > 0;
  await refreshWorkflows(name);
  renderWorkflowFormEditor();
  workflowFormSetStatus(`已保存工作流 ${name} 和运行表单。`, "success");
  return name;
}

window.workflowFormLoaded = async (name, currentWorkflow) => {
  workflowFormVersion += 1;
  const version = workflowFormVersion;
  workflowFormConfigured = false;
  workflowFormLoading = Boolean(name);
  workflowFormInputs = workflowFormInputDefinitions(currentWorkflow);
  workflowFormFields = workflowFormDefaults(workflowFormInputs);
  renderWorkflowFormEditor();
  if (!name) {
    workflowFormLoading = false;
    workflowFormSetStatus("保存工作流后即可预览和打开运行表单。");
    return;
  }
  try {
    const response = await fetch(`/api/workflow-forms/${encodeURIComponent(name)}`);
    const result = await response.json();
    if (version !== workflowFormVersion) return;
    if (!response.ok) throw new Error(result.error || "无法读取运行表单。");
    workflowFormInputs = Array.isArray(result.inputs) ? result.inputs : workflowFormInputs;
    workflowFormFields = workflowFormDefaults(workflowFormInputs, result.fields || []);
    workflowFormConfigured = result.fields.length > 0;
    workflowFormLoading = false;
    renderWorkflowFormEditor();
    workflowFormSetStatus((result.fields || []).length ? "已载入已保存的运行表单。" : "为每项已有输入配置业务表单字段。");
  } catch (error) {
    if (version === workflowFormVersion) {
      workflowFormLoading = false;
      renderWorkflowFormEditor();
      workflowFormSetStatus(error.message, "error");
    }
  }
};

window.workflowFormSaved = async name => {
  const response = await fetch(`/api/workflow-forms/${encodeURIComponent(name)}`, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({fields: workflowFormFields})
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "无法保存运行表单。");
  workflowFormFields = result.fields || workflowFormFields;
  workflowFormConfigured = workflowFormFields.length > 0;
  workflowFormLoading = false;
  renderWorkflowFormEditor();
  workflowFormSetStatus(`已保存工作流 ${name} 和运行表单。`, "success");
};

window.workflowFormExampleLoaded = fields => {
  workflowFormConfigured = false;
  workflowFormLoading = false;
  workflowFormFields = fields || [];
  workflowFormInputs = workflowFormInputDefinitions(workflow);
  renderWorkflowFormEditor();
  workflowFormSetStatus("已载入示例字段。保存工作流后即可填写运行表单。", "success");
  document.getElementById("workflow-form-panel").scrollIntoView({behavior: "smooth", block: "start"});
};

window.loadWorkflowFormExample = async () => {
  workflowFormSetStatus("正在载入文本整理示例…");
  const response = await fetch("/api/workflow-forms/example");
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "无法载入文本整理示例。");
  install(result.workflow);
  document.getElementById("save-name").value = result.name || "text-organizer";
  window.workflowFormExampleLoaded(result.fields);
};

if (document.getElementById("save-workflow-form")) {
  document.getElementById("save-workflow-form").onclick = () => workflowFormPersist().catch(error => workflowFormSetStatus(error.message, "error"));
  document.getElementById("preview-workflow-form").onclick = () => {
    const preview = document.getElementById("workflow-form-preview");
    preview.hidden = !preview.hidden;
    if (!preview.hidden) workflowFormBuildForm(preview, {preview: true});
  };
  document.getElementById("open-run-form").onclick = () => {
    if (sourceWorkflow) window.open(`/forms/${encodeURIComponent(sourceWorkflow)}`, "_blank", "noopener");
  };
  document.getElementById("load-form-example").onclick = () => window.loadWorkflowFormExample().catch(error => workflowFormSetStatus(error.message, "error"));
}

window.renderWorkflowFormEditor = renderWorkflowFormEditor;
window.workflowFormBuildForm = workflowFormBuildForm;
window.workflowFormSetStatus = workflowFormSetStatus;
