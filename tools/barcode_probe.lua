-- Investigation only. Plays two controller inputs and observes the unmodified game.
-- Each words.txt line is P1 + 65536 * P2, with the normal 16-bit SNES pad layout.
local job = dofile(JOB..'/job.lua')
local keys = {'B','Y','Select','Start','Up','Down','Left','Right','A','X','L','R'}
local function put(name, value)
  local file = assert(io.open(JOB..'/'..name, 'wb'))
  file:write(value)
  file:close()
end
local ok, err = pcall(function()
  client.unpause()
  client.enablerewind(false)
  client.speedmode(3200)
  emu.limitframerate(false)
  memory.usememorydomain('WRAM')
  local b, w = memory.readbyte, memory.read_u16_le
  local function pad(player, value, target)
    for k = 1, 12 do target['P'..player..' '..keys[k]] = math.floor(value / 2^(16-k)) % 2 == 1 end
  end
  local function state(n)
    return string.format('%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d\n', n,
      b(0x2c), b(0x2e), b(0x30), b(0x100), b(0x124), b(0x148),
      w(0x1012), w(0x1112), b(0x10c1), b(0x11c1), w(0x20), w(0x22),
      w(0x1018), w(0x1016), w(0x1118), w(0x1116), w(0x10a2), w(0x11a2),
      w(0x10a6), w(0x11a6), w(0x11ea), b(0x11c0),
      w(0x101c), w(0x101a), w(0x111c), w(0x111a))
  end
  if job.state then savestate.load(job.state, true) end
  local snapshots = {}
  for _, n in ipairs(job.snapshots or {}) do snapshots[n] = true end
  local log, prior = {state(0)}, ''
  local n = 0
  put('alive.txt', '0')
  for line in io.lines(JOB..'/words.txt') do
    local word = tonumber(line)
    if word then
      local p1, p2 = word % 65536, math.floor(word / 65536)
      local target = {}
      pad(1, p1, target)
      pad(2, p2, target)
      joypad.set(target)
      emu.frameadvance()
      n = n + 1
      local now = state(n)
      local signature = now:match('^%d+,(.*)')
      if signature ~= prior or n % 60 == 0 then log[#log+1] = now prior = signature end
      if snapshots[n] then
        client.screenshot(JOB..'/shot-'..n..'.png')
        put('ram-'..n..'.bin', memory.read_bytes_as_binary_string(0, 131072, 'WRAM'))
        savestate.save(JOB..'/state-'..n..'.State', true)
      end
      if n % 60 == 0 then put('alive.txt', tostring(n)) end
    end
  end
  put('trace.csv', table.concat(log))
  put('end.ram', memory.read_bytes_as_binary_string(0, 131072, 'WRAM'))
  savestate.save(JOB..'/end.State', true)
  client.screenshot(JOB..'/end.png')
end)
put('status.txt', ok and 'done' or 'error: '..tostring(err))
client.exit()
