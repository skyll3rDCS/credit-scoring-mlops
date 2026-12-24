"use strict";

const MONTHS = ["сен", "авг", "июл", "июн", "май", "апр"];
const PAY_FIELDS = ["PAY_0", "PAY_2", "PAY_3", "PAY_4", "PAY_5", "PAY_6"];
const DEFAULTS = {
  PAY: [2, 2, -1, -1, -2, -2],
  BILL_AMT: [3913, 3102, 689, 0, 0, 0],
  PAY_AMT: [0, 689, 0, 0, 0, 0],
};

function numberInput(name, label, value, attrs) {
  const wrapper = document.createElement("label");
  wrapper.textContent = label + " ";
  const input = document.createElement("input");
  input.type = "number";
  input.name = name;
  input.value = value;
  input.required = true;
  Object.entries(attrs).forEach(([key, val]) => input.setAttribute(key, val));
  wrapper.appendChild(input);
  return wrapper;
}

function buildMonthlyFields() {
  const pay = document.getElementById("pay-status");
  const bills = document.getElementById("bill-amounts");
  const payments = document.getElementById("pay-amounts");
  MONTHS.forEach((month, index) => {
    pay.appendChild(numberInput(PAY_FIELDS[index], month, DEFAULTS.PAY[index], { min: -2, max: 9, step: 1 }));
    bills.appendChild(numberInput(`BILL_AMT${index + 1}`, month, DEFAULTS.BILL_AMT[index], { step: 1 }));
    payments.appendChild(numberInput(`PAY_AMT${index + 1}`, month, DEFAULTS.PAY_AMT[index], { min: 0, step: 1 }));
  });
}

function collectPayload(form) {
  const payload = {};
  new FormData(form).forEach((value, key) => {
    if (key === "client_id") {
      if (value) payload.client_id = value;
    } else {
      payload[key] = Number(value);
    }
  });
  return payload;
}

function showResult(result) {
  const percent = (result.probability * 100).toFixed(1);
  document.getElementById("probability").textContent = `P(дефолт) = ${percent}%`;
  document.getElementById("decision").textContent =
    result.prediction === 1 ? "Высокий риск дефолта" : "Риск дефолта ниже порога";
  document.getElementById("decision").className = result.prediction === 1 ? "risk-high" : "risk-low";
  const fill = document.getElementById("meter-fill");
  fill.style.width = `${percent}%`;
  fill.className = "meter-fill " + (result.prediction === 1 ? "risk-high-bg" : "risk-low-bg");
  document.getElementById("model-version").textContent = result.model_version;
  document.getElementById("variant").textContent = result.variant;
  document.getElementById("cached").textContent = result.cached ? "да" : "нет";
  document.getElementById("request-id").textContent = result.request_id;
  document.getElementById("result").hidden = false;
}

async function onSubmit(event) {
  event.preventDefault();
  const error = document.getElementById("error");
  error.hidden = true;
  try {
    const response = await fetch("api/predict", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectPayload(event.target)),
    });
    const body = await response.json();
    if (!response.ok) {
      throw new Error(typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail));
    }
    showResult(body);
  } catch (exc) {
    error.textContent = `Ошибка: ${exc.message}`;
    error.hidden = false;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  buildMonthlyFields();
  document.getElementById("scoring-form").addEventListener("submit", onSubmit);
});
