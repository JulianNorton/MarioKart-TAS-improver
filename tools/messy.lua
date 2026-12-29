-- Runs inside BizHawk (measure_memory.py starts it). A bad driver: it follows a known way round the map, and now and then it does something foolish.
-- It only reads the game and presses buttons, and it writes these down in words.out, one number per frame from the countdown on.
local job = dofile(JOB..'/job.lua')
local function put(name, text) local f = assert(io.open(JOB..'/'..name, 'wb')) f:write(text) f:close() end
local keys = {'B','Y','Select','Start','Up','Down','Left','Right','A','X','L','R'}
local B, Y, LEFT, RIGHT, A, X, L, R = 0x8000, 0x4000, 0x200, 0x100, 0x80, 0x40, 0x20, 0x10

local ok, err = pcall(function()
  client.unpause() client.enablerewind(false) memory.usememorydomain('WRAM')
  local b, w = memory.readbyte, memory.read_u16_le
  local random = math.random math.randomseed(job.seed)
  local function press(v) local pad = {} for k = 1, 12 do pad['P1 '..keys[k]] = math.floor(v / 2^(16-k)) % 2 == 1 end joypad.set(pad) end
  for try = 1, 5 do savestate.load(job.state, true) if b(0x124) == job.map and b(0x1012) == job.driver then break end emu.frameadvance() end
  assert(b(0x124) == job.map and b(0x1012) == job.driver, 'the state of the countdown could not be loaded')
  client.speedmode(3200) emu.limitframerate(false)
  local first, way, done = {}, {}, {}
  for line in io.lines(JOB..'/words.txt') do first[#first+1] = tonumber(line) end         -- the countdown
  for line in io.lines(JOB..'/way.txt') do local x, y = line:match('(%S+) (%S+)') way[#way+1] = {tonumber(x), tonumber(y)} end

  local mood, left, junk, held, at = 'drive', job.calm, 0, 0, {0, 0}
  local function follow(step)
    local x, y, best, near = w(0x1018), w(0x101c), 1e9, 1
    for i, p in ipairs(way) do local d = (p[1]-x)^2 + (p[2]-y)^2 if d < best then best, near = d, i end end
    local p, speed = way[(near - 1 + step) % #way + 1], memory.read_s16_le(0x10ea)
    local want = math.atan(p[1]-x, y-p[2]) / (2 * math.pi) * 65536
    local off = (want - w(0x102a) + 32768) % 65536 - 32768             -- the way that the kart looks, against the way that it should go
    local v = speed < (math.abs(off) < 3500 and job.speed or 260) and B or 0
    if off > 900 then v = v + RIGHT elseif off < -900 then v = v + LEFT end
    return v
  end
  local function noise() local v = 0 for _, k in ipairs{B, Y, LEFT, RIGHT, A, X, L, R} do if random() < (k == B and .7 or .25) then v = v + k end end return v end
  for n = 1, job.most do
    local v
    if n <= #first then v = first[n] else
      left = left - 1
      if left <= 0 then
        if mood == 'drive' then
          local all = {'noise', 'noise', 'back', 'stand', 'spin', 'hop', 'hop', 'items', 'brake', 'both', 'hold', 'hold', 'slide', 'slide'}
          mood, left = all[random(#all)], random(10, job.foolish)
          if mood == 'hold' then held = noise() elseif mood == 'slide' then held = B + (random() < .5 and LEFT or RIGHT) + (random() < .5 and L or R) end
          if held > 0 and random() < .5 then left = random(200, 900) end      -- long enough for every counter of the game
        else mood, left, held = 'drive', random(30, math.max(30, job.calm)), 0 end
      end
      if n % 120 == 0 then local x, y = w(0x1018), w(0x101c) if mood == 'drive' and math.abs(x-at[1]) + math.abs(y-at[2]) < 6 then mood, left = 'noise', 50 end at = {x, y} end
      if n % 6 == 0 then junk = noise() end
      if mood == 'drive' then v = follow(1)
      elseif mood == 'back' then v = follow(#way - 1)
      elseif mood == 'stand' then v = 0
      elseif mood == 'spin' then v = B + LEFT
      elseif mood == 'hop' then v = follow(1) + (n % 20 < 14 and R or 0) + (n % 34 < 5 and L or 0)
      elseif mood == 'items' then v = follow(1) + (n % 8 < 4 and A or 0) + (n % 14 < 7 and X or 0)
      elseif mood == 'brake' then v = Y + (n % 40 < 20 and LEFT or RIGHT)
      elseif mood == 'hold' or mood == 'slide' then v = held
      elseif mood == 'both' then v = B + LEFT + RIGHT + (n % 16 < 8 and R or 0)
      else v = junk end
    end
    press(v) emu.frameadvance() done[n] = v
    if n % 60 == 0 then put('alive.txt', n) end
    if b(0x10c1) >= job.finish then break end
  end
  put('words.out', table.concat(done, '\n'))
end)
put('status.txt', ok and 'done' or 'error: '..tostring(err))
client.exit()
