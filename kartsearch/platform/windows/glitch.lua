-- Runs inside BizHawk (core/glitch.py starts it): plays a way through the menus that uses both pads (pad 1 + 65536 * pad 2) and keeps states. It never writes into the game.
local job = dofile(JOB..'/job.lua')
local function put(name, text) local f = assert(io.open(JOB..'/'..name, 'wb')) f:write(text) f:close() end
local keys = {'B','Y','Select','Start','Up','Down','Left','Right','A','X','L','R'}

local ok, err = pcall(function()
  client.unpause() client.enablerewind(false) client.speedmode(6400) emu.limitframerate(false) memory.usememorydomain('WRAM')
  local b, w = memory.readbyte, memory.read_u16_le
  local function step(v)
    local pad = {} for k = 1, 12 do pad['P1 '..keys[k]] = (v >> (16 - k)) & 1 == 1 pad['P2 '..keys[k]] = (v >> (32 - k)) & 1 == 1 end
    joypad.set(pad) emu.frameadvance()
  end
  put('alive.txt', 0)
  if job.state then savestate.load(JOB..'/'..job.state, true) end
  local n = 0
  for line in io.lines(JOB..'/words.txt') do step(tonumber(line)) n = n + 1 if n % 200 == 0 then put('alive.txt', n) end end
  if job.menu then savestate.save(JOB..'/menu.State', true) return end
  local before, go = memorysavestate.savecorestate(), nil
  local still = false                   -- the clock of the race before is still there at first
  for i = 1, 900 do step(0) local runs = b(0x100) > 0 if runs and still and b(0x148) > 0 then go = i break end still = not runs end
  assert(go and go >= job.countdown, 'the race did not start')
  memorysavestate.loadcorestate(before)
  for i = 1, go - job.countdown do step(0) end
  savestate.save(JOB..'/countdown.State', true)
  for i = 1, job.countdown do step(0) end
  put('vram.bin', memory.read_bytes_as_binary_string(0, 65536, 'VRAM')) put('cgram.bin', memory.read_bytes_as_binary_string(0x3a80, 512, 'WRAM'))
  put('start.txt', go..' '..b(0x124)..' '..w(0x1012))
end)
put('status.txt', ok and 'done' or 'error: '..tostring(err)) client.exit()
