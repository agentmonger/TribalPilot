Add-Type -AssemblyName System.Speech
$jobs = Get-Content -Raw 'demo-take\wav\jobs.json' | ConvertFrom-Json
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.Rate = 0
foreach ($j in $jobs) {
  $s.SetOutputToWaveFile('demo-take\wav\n' + $j.i + '.wav')
  $s.Speak($j.text)
}
$s.Dispose()
