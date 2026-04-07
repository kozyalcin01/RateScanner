// RateScanner — Google Apps Script Web App
// Bu script HTML frontend ile Google Sheets arasında köprü görevi görür.
// Deploy: Extensions > Apps Script > Deploy > New Deployment > Web App

var SPREADSHEET_ID = "1ZGCpCnakN1mHVYepXcJK-oOiZRg61nray4sWbpwNI3k";

// ── GET istekleri ─────────────────────────────────────────────────────────────
function doGet(e) {
  var action = e.parameter.action || "";
  var limit  = parseInt(e.parameter.limit) || 50;
  var result;

  try {
    if (action === "getBanks") {
      result = getBanks();
    } else if (action === "getRates") {
      result = getSheetData("rates_data", limit);
    } else if (action === "getAlerts") {
      result = getSheetData("alert_log", limit);
    } else {
      result = { status: "error", message: "Bilinmeyen action: " + action };
    }
  } catch (err) {
    result = { status: "error", message: err.toString() };
  }

  var output = ContentService.createTextOutput(JSON.stringify(result));
  output.setMimeType(ContentService.MimeType.JSON);
  output.setHeader = function() {};  // CORS — Apps Script bunu desteklemiyor ama frontend fetch ile halleder
  return output;
}

// ── POST istekleri ────────────────────────────────────────────────────────────
function doPost(e) {
  var data;
  try {
    data = JSON.parse(e.postData.contents);
  } catch (err) {
    return jsonResponse({ status: "error", message: "JSON parse hatası: " + err.toString() });
  }

  var action = data.action || "";
  var result;

  try {
    if (action === "addBank") {
      result = addBank(data);
    } else if (action === "deleteBank") {
      result = deleteBank(data);
    } else {
      result = { status: "error", message: "Bilinmeyen action: " + action };
    }
  } catch (err) {
    result = { status: "error", message: err.toString() };
  }

  return jsonResponse(result);
}

// ── Banka ekle / güncelle ─────────────────────────────────────────────────────
function addBank(data) {
  var ss   = SpreadsheetApp.openById(SPREADSHEET_ID);
  var ws   = ss.getSheetByName("config");
  var rows = ws.getDataRange().getValues();

  // Header satırını atla (index 0), aynı banka+vade var mı bul
  for (var i = 1; i < rows.length; i++) {
    if (rows[i][0] === data.bank_name && rows[i][2] === data.term_label) {
      // Güncelle
      ws.getRange(i + 1, 1, 1, 7).setValues([[
        data.bank_name,
        data.url,
        data.term_label,
        data.threshold_pct || 0.25,
        "TRUE",
        data.chat_id || "",
        rows[i][6]  // added_at değişmesin
      ]]);
      return { status: "ok", message: "Güncellendi: " + data.bank_name };
    }
  }

  // Yeni satır ekle
  ws.appendRow([
    data.bank_name,
    data.url,
    data.term_label,
    data.threshold_pct || 0.25,
    "TRUE",
    data.chat_id || "",
    new Date().toISOString()
  ]);
  return { status: "ok", message: "Eklendi: " + data.bank_name };
}

// ── Banka pasifleştir ─────────────────────────────────────────────────────────
function deleteBank(data) {
  var ss   = SpreadsheetApp.openById(SPREADSHEET_ID);
  var ws   = ss.getSheetByName("config");
  var rows = ws.getDataRange().getValues();

  for (var i = 1; i < rows.length; i++) {
    if (rows[i][0] === data.bank_name && rows[i][2] === data.term_label) {
      ws.getRange(i + 1, 5).setValue("FALSE");  // is_active = FALSE
      return { status: "ok", message: "Pasifleştirildi: " + data.bank_name };
    }
  }
  return { status: "error", message: "Banka bulunamadı: " + data.bank_name };
}

// ── Tüm aktif bankaları getir ─────────────────────────────────────────────────
function getBanks() {
  var ss   = SpreadsheetApp.openById(SPREADSHEET_ID);
  var ws   = ss.getSheetByName("config");
  var rows = ws.getDataRange().getValues();

  if (rows.length < 2) return { status: "ok", data: [] };

  var headers = rows[0];
  var result  = [];
  for (var i = 1; i < rows.length; i++) {
    var obj = {};
    for (var j = 0; j < headers.length; j++) {
      obj[headers[j]] = rows[i][j];
    }
    result.push(obj);
  }
  return { status: "ok", data: result };
}

// ── Genel sekme verisi getir (son N satır) ─────────────────────────────────────
function getSheetData(sheetName, limit) {
  var ss   = SpreadsheetApp.openById(SPREADSHEET_ID);
  var ws   = ss.getSheetByName(sheetName);
  var rows = ws.getDataRange().getValues();

  if (rows.length < 2) return { status: "ok", data: [] };

  var headers  = rows[0];
  var dataRows = rows.slice(1);            // header'ı çıkar
  var sliced   = dataRows.slice(-limit);   // son N satır

  var result = sliced.map(function(row) {
    var obj = {};
    for (var j = 0; j < headers.length; j++) {
      obj[headers[j]] = row[j];
    }
    return obj;
  });

  return { status: "ok", data: result };
}

// ── JSON response yardımcısı ──────────────────────────────────────────────────
function jsonResponse(obj) {
  var output = ContentService.createTextOutput(JSON.stringify(obj));
  output.setMimeType(ContentService.MimeType.JSON);
  return output;
}
