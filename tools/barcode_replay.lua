-- Replays a fixed P1/P2 input log. RAM is observed and savestates are only saved/loaded.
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
  if job.state then savestate.load(job.state, true) end
  local b, w = memory.readbyte, memory.read_u16_le
  local snapshots = {}
  for _, n in ipairs(job.snapshots or {}) do snapshots[n] = true end
  local events = assert(io.open(JOB..'/events.csv', 'w'))
  local previous = ''
  local frame = 0
  put('alive.txt', '0')
  for line in io.lines(JOB..'/words.txt') do
    local word = tonumber(line)
    if word then
      local target, p1, p2 = {}, word % 65536, math.floor(word / 65536)
      for k = 1, 12 do
        target['P1 '..keys[k]] = math.floor(p1 / 2^(16-k)) % 2 == 1
        target['P2 '..keys[k]] = math.floor(p2 / 2^(16-k)) % 2 == 1
      end
      joypad.set(target)
      emu.frameadvance()
      frame = frame + 1
      local signature = string.format('%d,%d,%d,%d,%d,%d', b(0x1012), b(0x11c1), b(0x10c1), b(0x124), b(0x2c), b(0x2e))
      if signature ~= previous then
        events:write(frame..','..signature..'\n')
        previous = signature
      end
      if snapshots[frame] then
        savestate.save(JOB..'/state-'..frame..'.State', true)
        client.screenshot(JOB..'/shot-'..frame..'.png')
        put('ram-'..frame..'.bin', memory.read_bytes_as_binary_string(0, 131072, 'WRAM'))
      end
      if frame % 600 == 0 then put('alive.txt', tostring(frame)) events:flush() end
    end
  end
  events:close()
  put('end.ram', memory.read_bytes_as_binary_string(0, 131072, 'WRAM'))
  savestate.save(JOB..'/end.State', true)
  client.screenshot(JOB..'/end.png')
  put('result.txt', string.format('%d %d %d %d', frame, b(0x1012), b(0x11c1), b(0x10c1)))
end)
put('status.txt', ok and 'done' or 'error: '..tostring(err))
client.exit()
