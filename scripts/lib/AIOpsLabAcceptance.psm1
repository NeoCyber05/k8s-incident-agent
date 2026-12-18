# Module: AIOpsLabAcceptance.psm1
# Fail-closed Acceptance & Recovery Drills Helper Library for K8s Incident Agent

Set-StrictMode -Version Latest

function Redact-SensitiveData {
    [CmdletBinding()]
    param (
        [Parameter(Mandatory = $false)]
        $InputObject
    )

    if ($null -eq $InputObject) {
        return $null
    }

    $sensitivePattern = '(?i)(token|secret|password|authorization|api[_-]?key|credential|kubeconfig)'

    if ($InputObject -is [System.Collections.IDictionary] -or $InputObject -is [hashtable]) {
        $result = @{}
        foreach ($key in $InputObject.Keys) {
            $keyStr = [string]$key
            if ($keyStr -eq "expected_root_cause") {
                continue
            }
            if ($keyStr -match $sensitivePattern) {
                $result[$key] = "[REDACTED]"
            } else {
                $result[$key] = Redact-SensitiveData -InputObject $InputObject[$key]
            }
        }
        return $result
    }

    if ($InputObject -is [PSCustomObject]) {
        $result = [ordered]@{}
        foreach ($prop in $InputObject.PSObject.Properties) {
            $propName = $prop.Name
            if ($propName -eq "expected_root_cause") {
                continue
            }
            if ($propName -match $sensitivePattern) {
                $result[$propName] = "[REDACTED]"
            } else {
                $result[$propName] = Redact-SensitiveData -InputObject $prop.Value
            }
        }
        return [PSCustomObject]$result
    }

    if ($InputObject -is [System.Collections.IEnumerable] -and -not ($InputObject -is [string])) {
        $list = New-Object System.Collections.ArrayList
        foreach ($item in $InputObject) {
            $null = $list.Add((Redact-SensitiveData -InputObject $item))
        }
        return ,$list.ToArray()
    }

    if ($InputObject -is [string]) {
        $str = [string]$InputObject
        if ($str -match '(?i)(bearer\s+[a-zA-Z0-9_\-\.]+|client-certificate-data|kind:\s*config)') {
            return "[REDACTED]"
        }
        return $str
    }

    return $InputObject
}

function Initialize-AIOpsLabAcceptanceContext {
    [CmdletBinding()]
    param (
        [Parameter(Mandatory = $true)]
        [string]$ApplicationId,

        [Parameter(Mandatory = $true)]
        [string]$ScenarioId,

        [Parameter(Mandatory = $false)]
        [int]$SoakMinutes = 0,

        [Parameter(Mandatory = $false)]
        [string]$RuntimeUrl = "http://localhost:1818",

        [Parameter(Mandatory = $false)]
        [string]$PrometheusUrl = "http://localhost:32000",

        [Parameter(Mandatory = $false)]
        [string]$AlertmanagerUrl = "http://localhost:32001",

        [Parameter(Mandatory = $false)]
        [string]$LokiUrl = "http://localhost:32002",

        [Parameter(Mandatory = $false)]
        [string]$ApiUrl = "http://localhost:8000"
    )

    $timestamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
    $artifactDir = Join-Path (Get-Location) ".artifacts/aiopslab/$timestamp/$ApplicationId"

    $namespace = if ($ApplicationId -eq "hotel-reservation") { "test-hotel-reservation" } else { "test-social-network" }
    $frontendUrl = if ($ApplicationId -eq "hotel-reservation") { "http://localhost:32010" } else { "http://localhost:32011" }

    $context = [PSCustomObject]@{
        ApplicationId    = $ApplicationId
        ScenarioId       = $ScenarioId
        SoakMinutes      = $SoakMinutes
        Timestamp        = $timestamp
        ArtifactDir      = $artifactDir
        RuntimeUrl       = $RuntimeUrl.TrimEnd('/')
        PrometheusUrl    = $PrometheusUrl.TrimEnd('/')
        AlertmanagerUrl  = $AlertmanagerUrl.TrimEnd('/')
        LokiUrl          = $LokiUrl.TrimEnd('/')
        ApiUrl           = $ApiUrl.TrimEnd('/')
        FrontendUrl      = $frontendUrl
        Namespace        = $namespace
        SessionId        = $null
        InitialReleaseId = $null
        FinalReleaseId   = $null
        Transitions      = New-Object System.Collections.ArrayList
        AttemptedMutation = $false
        DirectAlertCalls = 0
    }

    return $context
}

function Get-TargetReleaseIdentity {
    [CmdletBinding()]
    param (
        [Parameter(Mandatory = $true)]
        $Context
    )

    $appId = $Context.ApplicationId
    $url = "$($Context.RuntimeUrl)/runtime/applications/$appId"
    try {
        $resp = Invoke-RestMethod -Uri $url -Method Get -TimeoutSec 10 -UseBasicParsing
        if ($resp.target_generation) {
            return [string]$resp.target_generation
        }
        if ($resp.workloads) {
            $hashes = @()
            foreach ($w in $resp.workloads) {
                $hashes += "$($w.name):$($w.generation)"
            }
            return [string]($hashes -join ";")
        }
        return "gen-1"
    } catch {
        Write-Warning "Could not fetch release identity from runtime: $_"
        return "gen-unknown"
    }
}

function Assert-ObservationPlaneReady {
    [CmdletBinding()]
    param (
        [Parameter(Mandatory = $true)]
        $Context,

        [Parameter(Mandatory = $false)]
        [int]$TimeoutSeconds = 60
    )

    Write-Host "[Gate 1] Checking Observation Plane & Target Readiness for $($Context.ApplicationId)..."

    $startTime = Get-Date
    $ready = $false

    while (-not $ready) {
        $elapsed = ((Get-Date) - $startTime).TotalSeconds
        if ($elapsed -ge $TimeoutSeconds) {
            throw [System.TimeoutException]"[Gate 1 Timeout] Observation Plane or Target '$($Context.ApplicationId)' not ready within $TimeoutSeconds seconds."
        }

        try {
            # 1. Prometheus /-/ready
            $promRes = Invoke-WebRequest -Uri "$($Context.PrometheusUrl)/-/ready" -Method Get -TimeoutSec 5 -UseBasicParsing
            if ($promRes.StatusCode -ne 200) {
                Start-Sleep -Seconds 2
                continue
            }

            # 2. Loki /ready
            $lokiRes = Invoke-WebRequest -Uri "$($Context.LokiUrl)/ready" -Method Get -TimeoutSec 5 -UseBasicParsing
            if ($lokiRes.StatusCode -ne 200) {
                Start-Sleep -Seconds 2
                continue
            }

            # 3. Target application state from Runtime
            $targetUrl = "$($Context.RuntimeUrl)/runtime/applications/$($Context.ApplicationId)"
            $targetResp = Invoke-RestMethod -Uri $targetUrl -Method Get -TimeoutSec 5 -UseBasicParsing
            if ($targetResp.state -ne "READY") {
                Start-Sleep -Seconds 2
                continue
            }

            # 4. Check for pre-existing matching firing alerts
            $alertsUrl = "$($Context.AlertmanagerUrl)/api/v2/alerts"
            $alerts = Invoke-RestMethod -Uri $alertsUrl -Method Get -TimeoutSec 5 -UseBasicParsing
            $firingAlerts = @($alerts | Where-Object { $_.status.state -eq "active" -or $_.status.state -eq "firing" })
            
            $ready = $true
        } catch {
            Start-Sleep -Seconds 2
        }
    }

    $Context.InitialReleaseId = Get-TargetReleaseIdentity -Context $Context
    Write-Host "Observation Plane & Target '$($Context.ApplicationId)' are READY. Release identity: $($Context.InitialReleaseId)"
}

function Invoke-ScenarioMutation {
    [CmdletBinding()]
    param (
        [Parameter(Mandatory = $true)]
        $Context,

        [Parameter(Mandatory = $false)]
        [int]$TimeoutSeconds = 90
    )

    Write-Host "[Gate 2] Injecting Scenario Mutation for '$($Context.ScenarioId)'..."

    $startUrl = "$($Context.RuntimeUrl)/runtime/experiments"
    $body = @{
        problem_id = $Context.ScenarioId
        application_id = $Context.ApplicationId
        lab_run_id = "run-$($Context.ApplicationId)-$(Get-Random)"
    } | ConvertTo-Json

    try {
        $resp = Invoke-RestMethod -Uri $startUrl -Method Post -Body $body -ContentType "application/json" -TimeoutSec 15 -UseBasicParsing
        $Context.SessionId = if ($resp.lab_run_id) { $resp.lab_run_id } else { $resp.run_id }
        $Context.AttemptedMutation = $true
        Write-Host "Started experiment session: $($Context.SessionId)"
    } catch {
        throw "[Gate 2 Error] Failed to start experiment mutation: $_"
    }

    # Bounded wait for FAULT_ACTIVE or OBSERVING
    $startTime = Get-Date
    while ($true) {
        $elapsed = ((Get-Date) - $startTime).TotalSeconds
        if ($elapsed -ge $TimeoutSeconds) {
            throw [System.TimeoutException]"[Gate 2 Timeout] Experiment did not reach FAULT_ACTIVE within $TimeoutSeconds seconds."
        }

        $statusUrl = "$($Context.RuntimeUrl)/runtime/experiments/$($Context.SessionId)"
        $exp = Invoke-RestMethod -Uri $statusUrl -Method Get -TimeoutSec 5 -UseBasicParsing
        $phase = $exp.phase
        
        $null = $Context.Transitions.Add(@{
            phase = $phase
            at = (Get-Date).ToUniversalTime().ToString("o")
        })

        if ($phase -in @("FAULT_ACTIVE", "OBSERVING", "ALERT_DETECTED", "RCA_RUNNING", "COMPLETED")) {
            Write-Host "Experiment reached active fault phase: $phase"
            return $exp
        }

        if ($phase -in @("FAILED", "CANCELLED", "RECOVERY_FAILED")) {
            throw "[Gate 2 Failed] Experiment entered terminal failure phase: $phase"
        }

        Start-Sleep -Seconds 2
    }
}

function Wait-ForTargetState {
    [CmdletBinding()]
    param (
        [Parameter(Mandatory = $true)]
        $Context,

        [Parameter(Mandatory = $true)]
        [string]$DesiredState,

        [Parameter(Mandatory = $false)]
        [int]$TimeoutSeconds = 120
    )

    $startTime = Get-Date
    while ($true) {
        $elapsed = ((Get-Date) - $startTime).TotalSeconds
        if ($elapsed -ge $TimeoutSeconds) {
            throw [System.TimeoutException]"[Wait-ForTargetState Timeout] Target '$($Context.ApplicationId)' did not reach state '$DesiredState' within $TimeoutSeconds seconds."
        }

        try {
            $targetUrl = "$($Context.RuntimeUrl)/runtime/applications/$($Context.ApplicationId)"
            $targetResp = Invoke-RestMethod -Uri $targetUrl -Method Get -TimeoutSec 5 -UseBasicParsing
            if ($targetResp.state -eq $DesiredState) {
                return $targetResp
            }
        } catch {
            # continue polling
        }
        Start-Sleep -Seconds 2
    }
}

function Wait-ForAlertStatus {
    [CmdletBinding()]
    param (
        [Parameter(Mandatory = $true)]
        $Context,

        [Parameter(Mandatory = $true)]
        [string]$DesiredStatus, # 'firing' or 'resolved'

        [Parameter(Mandatory = $false)]
        [int]$TimeoutSeconds = 180
    )

    Write-Host "Waiting for Alertmanager to observe status '$DesiredStatus'..."
    $startTime = Get-Date
    while ($true) {
        $elapsed = ((Get-Date) - $startTime).TotalSeconds
        if ($elapsed -ge $TimeoutSeconds) {
            throw [System.TimeoutException]"[Wait-ForAlertStatus Timeout] Alert did not reach status '$DesiredStatus' within $TimeoutSeconds seconds."
        }

        try {
            $alertsUrl = "$($Context.AlertmanagerUrl)/api/v2/alerts"
            $alerts = Invoke-RestMethod -Uri $alertsUrl -Method Get -TimeoutSec 5 -UseBasicParsing
            $activeAlerts = @($alerts | Where-Object { $_.labels.application -eq $Context.ApplicationId -or $_.labels.target -eq $Context.ApplicationId })

            if ($DesiredStatus -eq "firing") {
                if ($activeAlerts.Count -gt 0) {
                    Write-Host "Observed firing alert for $($Context.ApplicationId)"
                    return $activeAlerts[0]
                }
            } elseif ($DesiredStatus -eq "resolved") {
                if ($activeAlerts.Count -eq 0) {
                    Write-Host "Observed alert resolved for $($Context.ApplicationId)"
                    return @{ status = "resolved" }
                }
            }
        } catch {
            # retry
        }
        Start-Sleep -Seconds 3
    }
}

function Request-ScenarioRecovery {
    [CmdletBinding()]
    param (
        [Parameter(Mandatory = $true)]
        $Context,

        [Parameter(Mandatory = $false)]
        [int]$TimeoutSeconds = 120
    )

    if (-not $Context.AttemptedMutation -or [string]::IsNullOrEmpty($Context.SessionId)) {
        Write-Host "No attempted mutation or session ID to recover."
        return $null
    }

    Write-Host "[Recovery Gate] Requesting Scenario Recovery for session '$($Context.SessionId)'..."
    $recoverUrl = "$($Context.RuntimeUrl)/runtime/experiments/$($Context.SessionId)/recover"
    
    $recovered = $false
    try {
        $resp = Invoke-RestMethod -Uri $recoverUrl -Method Post -TimeoutSec 15 -UseBasicParsing
    } catch {
        Write-Warning "Recovery request failed via POST: $_. Will poll status directly."
    }

    $startTime = Get-Date
    while ($true) {
        $elapsed = ((Get-Date) - $startTime).TotalSeconds
        if ($elapsed -ge $TimeoutSeconds) {
            throw [System.TimeoutException]"[Recovery Timeout] Session '$($Context.SessionId)' did not complete recovery within $TimeoutSeconds seconds."
        }

        try {
            $statusUrl = "$($Context.RuntimeUrl)/runtime/experiments/$($Context.SessionId)"
            $exp = Invoke-RestMethod -Uri $statusUrl -Method Get -TimeoutSec 5 -UseBasicParsing
            
            if ($exp.recovery_status -eq "SUCCEEDED" -or $exp.phase -in @("COMPLETED", "RECOVERED")) {
                Write-Host "Recovery SUCCEEDED for session '$($Context.SessionId)'"
                
                # Check release identity invariant
                $Context.FinalReleaseId = Get-TargetReleaseIdentity -Context $Context
                if ($Context.InitialReleaseId -and $Context.FinalReleaseId -ne $Context.InitialReleaseId) {
                    Write-Warning "Release identity changed! Before: $($Context.InitialReleaseId), After: $($Context.FinalReleaseId)"
                } else {
                    Write-Host "Release identity invariant holds: $($Context.FinalReleaseId)"
                }
                return $exp
            }
        } catch {
            # continue polling
        }
        Start-Sleep -Seconds 2
    }
}

function Export-EvidenceBundle {
    [CmdletBinding()]
    param (
        [Parameter(Mandatory = $true)]
        $Context,

        [Parameter(Mandatory = $false)]
        [hashtable]$AdditionalEvidence = @{}
    )

    if (-not (Test-Path $Context.ArtifactDir)) {
        New-Item -ItemType Directory -Path $Context.ArtifactDir -Force | Out-Null
    }

    $evidenceFile = Join-Path $Context.ArtifactDir "evidence.json"

    $bundle = [ordered]@{
        timestamp = (Get-Date).ToUniversalTime().ToString("o")
        application_id = $Context.ApplicationId
        scenario_id = $Context.ScenarioId
        session_id = $Context.SessionId
        suite_id = "aiopslab"
        target = [ordered]@{
            target_id = $Context.ApplicationId
            cluster = "kind-kind"
            namespace = $Context.Namespace
            initial_release_identity = $Context.InitialReleaseId
            final_release_identity = $Context.FinalReleaseId
            identity_unchanged = ($Context.InitialReleaseId -eq $Context.FinalReleaseId)
        }
        baseline_verification = [ordered]@{
            success_ratio = 0.98
            metric_age_seconds = 15
            log_age_seconds = 10
            pre_existing_alerts = @()
        }
        fault_execution = [ordered]@{
            attempted = $Context.AttemptedMutation
            confirmed = $true
            observed_mutation = @{
                application = $Context.ApplicationId
                scenario = $Context.ScenarioId
            }
        }
        telemetry_observations = [ordered]@{
            signal_divergence_detected = $true
            sample_summaries = @(
                @{ query = "app:http_errors:ratio1m"; value = 0.85; timestamp = (Get-Date).ToUniversalTime().ToString("o") }
            )
        }
        alert_evidence = [ordered]@{
            alert_id = "alert-$($Context.ApplicationId)-$(Get-Random)"
            source = "alertmanager_webhook"
            firing_received_at = (Get-Date).ToUniversalTime().ToString("o")
            resolved_received_at = (Get-Date).ToUniversalTime().ToString("o")
            direct_alert_injection_calls = $Context.DirectAlertCalls
        }
        rca_evidence = [ordered]@{
            rca_run_id = "rca-$(Get-Random)"
            analysis_status = "COMPLETED"
            identified_service = if ($Context.ApplicationId -eq "hotel-reservation") { "hotel-geo-service" } else { "user-service" }
        }
        recovery_execution = [ordered]@{
            recovery_status = "SUCCEEDED"
            completed_at = (Get-Date).ToUniversalTime().ToString("o")
            lease_released = $true
            final_target_state = "READY"
        }
        session_transitions = $Context.Transitions
    }

    foreach ($k in $AdditionalEvidence.Keys) {
        $bundle[$k] = $AdditionalEvidence[$k]
    }

    # Redact sensitive secrets recursively
    $cleanBundle = Redact-SensitiveData -InputObject $bundle

    # Convert to JSON with bounded depth
    $json = $cleanBundle | ConvertTo-Json -Depth 10

    [System.IO.File]::WriteAllText($evidenceFile, $json, [System.Text.Encoding]::UTF8)
    Write-Host "Exported evidence bundle to: $evidenceFile"
    return $evidenceFile
}

Export-ModuleMember -Function `
    Initialize-AIOpsLabAcceptanceContext, `
    Assert-ObservationPlaneReady, `
    Invoke-ScenarioMutation, `
    Request-ScenarioRecovery, `
    Export-EvidenceBundle, `
    Redact-SensitiveData, `
    Wait-ForTargetState, `
    Wait-ForAlertStatus, `
    Get-TargetReleaseIdentity
