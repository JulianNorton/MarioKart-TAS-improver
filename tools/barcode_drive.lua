-- Experimental reverse-course controller. Only joypad.set changes the running game.
local job = dofile(JOB..'/job.lua')
local function put(name, value)
  local f = assert(io.open(JOB..'/'..name, 'wb'))
  f:write(value)
  f:close()
end
local ok, err = pcall(function()
  client.unpause()
  client.enablerewind(false)
  client.speedmode(3200)
  emu.limitframerate(false)
  memory.usememorydomain('WRAM')
  savestate.load(job.state, true)
  local w, b = memory.read_u16_le, memory.readbyte
  local points = job.waypoints
  local index, n, last, unexpected = job.start_index or 1, 0, b(0x11c1), ''
  local track = assert(io.open(JOB..'/track.csv', 'w'))
  local transitions = assert(io.open(JOB..'/transitions.csv', 'w'))
  local inputs = assert(io.open(JOB..'/inputs.txt', 'w'))
  put('alive.txt', '0')
  local function delta(a, goal) return (goal - a + 32768) % 65536 - 32768 end
  for frame = 1, job.frames do
    local x, y, angle, speed = w(0x1118), w(0x111c), w(0x11a2), w(0x11ea)
    local tx, ty = points[2*index-1], points[2*index]
    if not tx then break end
    local dx, dy = tx-x, ty-y
    if dx*dx + dy*dy < 75*75 and index < #points/2 then
      index = index + 1
      tx, ty = points[2*index-1], points[2*index]
      dx, dy = tx-x, ty-y
    end
    local goal = math.floor(math.atan(dx, -dy) * 65536 / (2*math.pi)) % 65536
    local error = delta(angle, goal)
    local key = (math.abs(error) > 6000 and speed > 340) and 0x4000 or 0x8000
    if error > 1100 then key = key + 0x0100 end
    if error < -1100 then key = key + 0x0200 end
    local pad = {['P1 B']=false,['P1 Y']=false,['P1 Left']=false,['P1 Right']=false,
      ['P2 B']=key & 0x8000 ~= 0,['P2 Y']=key & 0x4000 ~= 0,
      ['P2 Left']=key & 0x0200 ~= 0,['P2 Right']=key & 0x0100 ~= 0}
    joypad.set(pad)
    emu.frameadvance()
    n = n + 1
    inputs:write(key..'\n')
    local lap = b(0x11c1)
    track:write(string.format('%d,%d,%d,%d,%d,%d,%d,%d,%d\n', n, x, y, angle, speed, lap, index, key, error))
    if lap ~= last then
      transitions:write(string.format('%d,%d,%d,%d,%d,%d\n', n, last, lap, b(0x1012), b(0x10c1), index))
      transitions:flush()
      if lap ~= (last - 1) % 256 then
        unexpected = 'reverse lap became '..lap..' from '..last
        savestate.save(JOB..'/unexpected.State', true)
        client.screenshot(JOB..'/unexpected.png')
        break
      end
      index = 1
      if lap == 0 or lap == 255 or lap == job.target_lap then
        savestate.save(JOB..'/state-'..n..'.State', true)
        client.screenshot(JOB..'/shot-'..n..'.png')
      end
      last = lap
    end
    if n % 600 == 0 then
      put('alive.txt', tostring(n))
    end
    if lap == job.target_lap then break end
  end
  track:close()
  transitions:close()
  inputs:close()
  savestate.save(JOB..'/end.State', true)
  client.screenshot(JOB..'/end.png')
  put('result.txt', n..' '..b(0x11c1)..' '..index..' '..unexpected)
end)
put('status.txt', ok and 'done' or 'error: '..tostring(err))
client.exit()
