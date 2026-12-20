// Global state for grouped data
var groupedData = Object.create(null);
var expandedGroups = Object.create(null);
var currentSortColumn = 1;
var currentSortDirection = 1; // 1 for ascending, -1 for descending

// Initialize table grouping on page load
document.addEventListener('DOMContentLoaded', function() {
  initializeGroupedTable();
});

// Initialize the grouped table
function initializeGroupedTable() {
  var table = document.getElementById("whiskeyTable");
  var tbody = table.getElementsByTagName("tbody")[0];
  var rows = Array.from(tbody.getElementsByTagName("tr"));
  
  // Group rows by name
  rows.forEach(function(row) {
    var name = row.getAttribute('data-name');
    if (!groupedData[name]) {
      groupedData[name] = [];
    }
    // Store the raw data from each row
    // Column indices: 0=expand icon, 1=name, 2=batch, 3=age, 4=proof, 5=release year
    var cells = row.getElementsByTagName("td");
    groupedData[name].push({
      name: name,
      batch: cells[2] ? cells[2].textContent : '',
      // batchHTML contains pre-rendered, server-side sanitized HTML from Jekyll
      // URLs are validated and escaped on the server before being inserted into links
      batchHTML: cells[2] ? cells[2].innerHTML : '',
      age: cells[3] ? cells[3].textContent : '',
      proof: cells[4] ? cells[4].textContent : '',
      releaseYear: cells[5] ? cells[5].textContent : ''
    });
  });
  
  var sortedGroupNames = Object.keys(groupedData).sort();
  sortedGroupNames.forEach(function(name) {
    if (groupedData[name].length > 1) {
      expandedGroups[name] = false;
    }
  });
  renderGroupedRows(tbody, sortedGroupNames);
  updateSortHeader(table);
}

// Toggle group expand/collapse
function toggleGroup(groupName) {
  var expanded = !expandedGroups[groupName];
  expandedGroups[groupName] = expanded;

  document.querySelectorAll('#whiskeyTable tbody tr').forEach(function(row) {
    if (row.getAttribute('data-group-name') === groupName) {
      updateGroupRow(row, expanded);
    }
  });
  updateToggleAllButton();
}

function updateGroupRow(row, expanded) {
  if (row.classList.contains('group-detail')) {
    row.classList.toggle('collapsed', !expanded);
  } else {
    var button = row.querySelector('.table-control');
    if (button) {
      updateExpandButton(button, expanded);
    }
  }
}

function setAllGroupsExpanded(expanded) {
  document.querySelectorAll('#whiskeyTable tbody tr').forEach(function(row) {
    updateGroupRow(row, expanded);
  });
  Object.keys(expandedGroups).forEach(function(name) {
    expandedGroups[name] = expanded;
  });
  updateToggleAllButton();
}

// Toggle all groups between expanded and collapsed
function toggleAllGroups() {
  setAllGroupsExpanded(!areAllGroupsExpanded());
}

function areAllGroupsExpanded() {
  var groupNames = Object.keys(expandedGroups);
  return groupNames.length > 0 && groupNames.every(function(name) {
    return expandedGroups[name];
  });
}

function updateToggleAllButton() {
  updateExpandButton(document.getElementById('toggle-all-groups'), areAllGroupsExpanded());
}

function updateExpandButton(button, expanded) {
  button.setAttribute('aria-expanded', expanded);
  button.firstElementChild.textContent = expanded ? '▼' : '▶';
}

function updateSortHeader(table) {
  var previousHeader = table.tHead.querySelector('[aria-sort]');
  if (previousHeader) {
    previousHeader.removeAttribute('aria-sort');
  }
  table.tHead.rows[0].cells[currentSortColumn].setAttribute(
    'aria-sort', currentSortDirection === 1 ? 'ascending' : 'descending');
}

// Sort table functionality - sorts groups by selected column
function sortTable(columnIndex) {
  // Column mapping: 0=expand icon (no sort), 1=name, 2=batch, 3=age, 4=proof, 5=release year
  if (columnIndex === 0) return; // Don't sort by expand icon
  
  // Toggle sort direction if clicking the same column
  if (currentSortColumn === columnIndex) {
    currentSortDirection *= -1;
  } else {
    currentSortColumn = columnIndex;
    currentSortDirection = 1; // Default to ascending
  }
  
  // Get column name for sorting
  var columnMap = {
    1: 'name',
    2: 'batch',
    3: 'age',
    4: 'proof',
    5: 'releaseYear'
  };
  var sortKey = columnMap[columnIndex];
  
  // Helper function to compare values based on sort key
  var compareValues = function(valA, valB) {
    // Handle numeric columns (age, proof, releaseYear)
    if (sortKey === 'age' || sortKey === 'proof' || sortKey === 'releaseYear') {
      valA = parseFloat(valA) || 0;
      valB = parseFloat(valB) || 0;
      return (valA - valB) * currentSortDirection;
    }
    
    // String comparison for name and batch
    if (valA < valB) return -1 * currentSortDirection;
    if (valA > valB) return 1 * currentSortDirection;
    return 0;
  };
  
  // Sort items within each group
  Object.keys(groupedData).forEach(function(groupName) {
    groupedData[groupName].sort(function(a, b) {
      return compareValues(a[sortKey], b[sortKey]);
    });
  });
  
  // Sort the groups based on the first item in each group
  var sortedGroupNames = Object.keys(groupedData).sort(function(a, b) {
    var valA = groupedData[a][0][sortKey];
    var valB = groupedData[b][0][sortKey];
    return compareValues(valA, valB);
  });
  
  // Rebuild the table with sorted groups
  var table = document.getElementById("whiskeyTable");
  renderGroupedRows(table.tBodies[0], sortedGroupNames);
  updateSortHeader(table);
  filterTable();
}

function renderGroupedRows(tbody, sortedGroupNames) {
  tbody.innerHTML = '';
  
  sortedGroupNames.forEach(function(name) {
    var group = groupedData[name];
    
    // Create group header row from first item
    var headerRow = document.createElement('tr');
    headerRow.classList.add('group-header');
    headerRow.setAttribute('data-group-name', name);
    
    var expandCell = document.createElement('td');
    expandCell.classList.add('expand-icon');
    if (group.length > 1) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'table-control';
      button.setAttribute('aria-label', 'Batches for ' + name);
      var arrow = document.createElement('span');
      arrow.className = 'expand-arrow';
      arrow.setAttribute('aria-hidden', 'true');
      button.appendChild(arrow);
      updateExpandButton(button, expandedGroups[name]);
      button.onclick = function() {
        toggleGroup(name);
      };
      expandCell.appendChild(button);
    }
    headerRow.appendChild(expandCell);
    
    var nameCell = document.createElement('td');
    nameCell.textContent = name;
    if (group.length > 1) {
      var count = document.createElement('span');
      count.className = 'batch-count';
      count.textContent = '(' + group.length + ')';
      nameCell.append(' ', count);
    }
    headerRow.appendChild(nameCell);
    
    // Add data from first item
    var batchCell = document.createElement('td');
    batchCell.innerHTML = group[0].batchHTML;
    headerRow.appendChild(batchCell);
    
    var ageCell = document.createElement('td');
    ageCell.textContent = group[0].age;
    headerRow.appendChild(ageCell);
    
    var proofCell = document.createElement('td');
    proofCell.textContent = group[0].proof;
    headerRow.appendChild(proofCell);
    
    var yearCell = document.createElement('td');
    yearCell.textContent = group[0].releaseYear;
    headerRow.appendChild(yearCell);
    
    tbody.appendChild(headerRow);
    
    // Add detail rows (collapsed or expanded based on saved state)
    if (group.length > 1) {
      for (var i = 1; i < group.length; i++) {
        var detailRow = document.createElement('tr');
        detailRow.classList.add('group-detail');
        if (!expandedGroups[name]) {
          detailRow.classList.add('collapsed');
        }
        detailRow.setAttribute('data-group-name', name);
        
        // Empty expand icon cell
        detailRow.appendChild(document.createElement('td'));
        
        // Add name cell for expanded rows
        var detailNameCell = document.createElement('td');
        detailNameCell.textContent = name;
        detailRow.appendChild(detailNameCell);
        
        // Add batch data
        var detailBatch = document.createElement('td');
        detailBatch.innerHTML = group[i].batchHTML;
        detailRow.appendChild(detailBatch);
        
        var detailAge = document.createElement('td');
        detailAge.textContent = group[i].age;
        detailRow.appendChild(detailAge);
        
        var detailProof = document.createElement('td');
        detailProof.textContent = group[i].proof;
        detailRow.appendChild(detailProof);
        
        var detailYear = document.createElement('td');
        detailYear.textContent = group[i].releaseYear;
        detailRow.appendChild(detailYear);
        
        tbody.appendChild(detailRow);
      }
    }
  });
}

// Filter table functionality (updated for grouped table)
function filterTable() {
  var searchInput = document.getElementById("searchInput").value.toLowerCase();
  var table = document.getElementById("whiskeyTable");
  var rows = table.getElementsByTagName("tr");
  
  // If searching, expand all groups
  if (searchInput !== "") {
    setAllGroupsExpanded(true);
  }
  
  for (var i = 1; i < rows.length; i++) {
    var row = rows[i];
    var cells = row.getElementsByTagName("td");
    
    if (cells.length > 0) {
      // Column indices: 0=expand icon, 1=name, 2=batch, 3=age, 4=proof, 5=release year
      var name = cells[1] ? cells[1].textContent.toLowerCase() : '';
      var batch = cells[2] ? cells[2].textContent.toLowerCase() : '';
      var age = cells[3] ? cells[3].textContent.toLowerCase() : '';
      var proof = cells[4] ? cells[4].textContent.toLowerCase() : '';
      var releaseYear = cells[5] ? cells[5].textContent.toLowerCase() : '';
      
      var searchMatch = searchInput === "" || 
                       name.includes(searchInput) || 
                       batch.includes(searchInput) ||
                       age.includes(searchInput) ||
                       proof.includes(searchInput) ||
                       releaseYear.includes(searchInput);
      
      if (searchMatch) {
        row.style.display = "";
      } else {
        row.style.display = "none";
      }
    }
  }
}
