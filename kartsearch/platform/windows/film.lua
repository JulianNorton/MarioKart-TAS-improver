-- Runs inside BizHawk (film.py starts it): plays a run as fast as it can and leaves a picture of every frame, and what the game read and counted in it.
-- It draws nothing and never writes into the game. The sound comes from BizHawk's own recorder.
local job = dofile(JOB..'/job.lua')
local function put(name, text) local f = assert(io.open(JOB..'/'..name, 'wb')) f:write(text) f:close() end
local keys = {'B','Y','Select','Start','Up','Down','Left','Right','A','X','L','R'}

local ok, err = pcall(function()
  client.unpause() client.enablerewind(false) memory.usememorydomain('WRAM')
  local b, w = memory.readbyte, memory.read_u16_le
  local function bcd(v) return math.floor(v / 16) * 10 + v % 16 end
  local function press(v) local pad = {} for k = 1, 12 do pad['P1 '..keys[k]] = math.floor(v / 2^(16-k)) % 2 == 1 end joypad.set(pad) end
  put('alive.txt', 0)
  local words = {} for line in io.lines(JOB..'/words.txt') do words[#words+1] = tonumber(line) end
  client.speedmode(6400) emu.limitframerate(false) client.frameskip(0)
  local there = false                   -- the emulator says nothing when it cannot load a state, so look whether this is the right race
  local lead = emu.framecount()         -- frames that the emulator ran before this script: they are in the sound too
  for try = 1, 5 do savestate.load(job.state, true) if b(0x124) == job.map and b(0x1012) == job.driver and b(0x148) > 0 then there = true break end emu.frameadvance() lead = lead + 1 end
  assert(there, 'the state of the countdown could not be loaded')
  put('lead.txt', lead)

  local rows = {}
  for i = 1, #words do
    press(words[i]) emu.frameadvance()
    client.screenshot(string.format('%s/frame-%05d.png', JOB, i))
    local row = {i, w(0x20), b(0x10c1)}
    for k = 1, 5 do local at = 0x0f2c + 6 * k row[#row+1] = bcd(b(at + 4)) * 6000 + bcd(b(at + 2)) * 100 + bcd(b(at + 1)) end          -- the game's own total at the end of each lap: hundredths, seconds, a byte that is always 0, minutes
    rows[#rows+1] = table.concat(row, ',')
    if i % 30 == 0 then put('alive.txt', i) end
  end
  put('film.csv', table.concat(rows, '\n')..'\n')
  for i = 1, job.tail do press(0) emu.frameadvance() end         -- so that the sound of the last frames is written too
end)
put('status.txt', ok and 'done' or 'error: '..tostring(err))
while true do emu.yield() end           -- film.py ends the emulator: leaving by itself while it records could open a question
