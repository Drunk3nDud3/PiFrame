const sourceKind=document.getElementById("source-kind");
function updateSource(){document.getElementById("smb-fields").hidden=sourceKind.value!=="smb";document.getElementById("local-fields").hidden=sourceKind.value!=="local";}
sourceKind.addEventListener("change",updateSource);updateSource();
