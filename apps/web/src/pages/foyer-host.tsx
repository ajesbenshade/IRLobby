import { Button } from '@/components/ui/button';
import { useAuth } from '@/hooks/useAuth';
import { errorMessage } from '@/lib/apiErrors';
import {
  CHURCH_CALENDAR_UNAVAILABLE_MESSAGE,
  churchHasWebsiteCalendar,
  isChurchCalendarUnavailable,
  listOnChurchCalendarValue,
} from '@/lib/churchCalendar';
import { CALENDAR_ADDRESS_WARNING, compressImageFile, parseCapacity } from '@/lib/foyer';
import { apiRequest } from '@/lib/queryClient';
import { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';

/** `datetime-local` is local wall time. The API wants an ISO instant. */
const localInputToIso = (value: string) => {
  const trimmed = value.trim();
  if (!trimmed) return '';
  const date = new Date(trimmed);
  return Number.isNaN(date.getTime()) ? '' : date.toISOString();
};

export default function FoyerHostPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const admin = Boolean(user?.isChurchAdmin);
  // "Post to the church website calendar" only when the host's church has one (has_website_calendar).
  const churchHasCalendar = churchHasWebsiteCalendar(user?.church);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [place, setPlace] = useState('');
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [capacity, setCapacity] = useState('');
  const [audience, setAudience] = useState<'everyone' | 'men' | 'women'>('everyone');
  const [ageMin, setAgeMin] = useState('');
  const [ageMax, setAgeMax] = useState('');
  const [calendar, setCalendar] = useState(false);
  const [hostAsChurch, setHostAsChurch] = useState(false);
  const [photo, setPhoto] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const postingRef = useRef(false);

  const submit = async () => {
    if (postingRef.current) return;
    const parsed = parseCapacity(capacity);
    if (!parsed.ok) {
      setError(parsed.message);
      return;
    }
    const startIso = localInputToIso(start);
    if (!title.trim()) {
      setError('Add a title.');
      return;
    }
    if (!startIso) {
      setError('Choose a date and time.');
      return;
    }
    const endIso = end.trim() ? localInputToIso(end) : '';
    if (end.trim() && !endIso) {
      setError('Choose an end time, or leave it blank.');
      return;
    }
    postingRef.current = true;
    setPending(true);
    setError(null);
    try {
      const response = await apiRequest('POST', '/api/activities/', {
        title: title.trim(),
        // The API rejects a blank description. The title is enough when the host leaves it empty.
        description: description.trim() || title.trim(),
        location: place.trim(),
        latitude: 0,
        longitude: 0,
        time: startIso,
        end_time: endIso || undefined,
        capacity: parsed.capacity,
        audience_gender: audience,
        age_min: ageMin.trim() ? Number(ageMin) : null,
        age_max: ageMax.trim() ? Number(ageMax) : null,
        list_on_church_calendar: listOnChurchCalendarValue(churchHasCalendar, calendar),
        host_kind: hostAsChurch ? 'church' : 'person',
      });
      const saved = (await response.json()) as { id: number | string };
      if (photo) {
        const blob = await compressImageFile(photo);
        const body = new FormData();
        body.append('image', blob, 'cover.jpg');
        try {
          await apiRequest('POST', `/api/activities/${saved.id}/photos/`, body);
        } catch {
          setError(
            'The gathering was posted, but the photo did not upload. You can add it from the gathering.',
          );
          navigate(`/app/activity/${saved.id}`);
          return;
        }
      }
      navigate('/app/gatherings');
    } catch (submitError) {
      if (isChurchCalendarUnavailable(submitError)) {
        // The whole save was rejected: keep the form open.
        setError(CHURCH_CALENDAR_UNAVAILABLE_MESSAGE);
        return;
      }
      setError(errorMessage(submitError, 'Unable to post this gathering.'));
    } finally {
      postingRef.current = false;
      setPending(false);
    }
  };

  return (
    <div className="mx-auto min-h-screen max-w-lg bg-[#f6f1ee] px-5 pb-28 pt-4">
      <div className="mb-4 flex items-center justify-between">
        <button type="button" className="text-[#a2033f]" onClick={() => navigate(-1)}>
          Cancel
        </button>
        <h1 className="text-[17px] font-semibold">Host a gathering</h1>
        <button
          type="button"
          className="font-semibold text-[#a2033f] disabled:opacity-60"
          disabled={pending}
          onClick={() => void submit()}
        >
          {pending ? 'Posting…' : 'Post'}
        </button>
      </div>
      <label className="mb-4 flex h-36 cursor-pointer flex-col items-center justify-center rounded-2xl border border-dashed border-[#e1dbd7] bg-white text-center">
        <span className="font-semibold text-[#a2033f]">Add a cover photo</span>
        <span className="text-sm text-[#6e6a68]">Choose from library or take a photo</span>
        <input
          aria-label="Cover photo"
          type="file"
          accept="image/*"
          className="hidden"
          onChange={(event) => setPhoto(event.target.files?.[0] ?? null)}
        />
        {photo ? <span className="mt-2 text-xs">{photo.name}</span> : null}
      </label>
      <Field label="Title" value={title} onChange={setTitle} />
      <Field label="Description" value={description} onChange={setDescription} multiline />
      <Field label="Place" value={place} onChange={setPlace} />
      <Field label="Date & time" value={start} onChange={setStart} type="datetime-local" />
      <Field label="Ends" value={end} onChange={setEnd} type="datetime-local" />
      <Field label="Capacity" value={capacity} onChange={setCapacity} placeholder="No limit" />
      <p className="mb-4 text-xs text-[#6e6a68]">Leave blank for no limit. Up to 500.</p>
      <p className="mb-2 text-sm font-semibold">Audience</p>
      <div className="mb-4 flex gap-2">
        {(['everyone', 'men', 'women'] as const).map((value) => (
          <button
            key={value}
            type="button"
            className={`rounded-full px-4 py-2 text-sm ${
              audience === value ? 'bg-[#a2033f] text-white' : 'bg-white'
            }`}
            onClick={() => setAudience(value)}
          >
            {value === 'everyone' ? 'Everyone' : value === 'men' ? 'Men' : 'Women'}
          </button>
        ))}
      </div>
      <p className="mb-2 text-sm font-semibold">Age range</p>
      <div className="mb-2 flex gap-2">
        <input
          aria-label="Min"
          placeholder="Min"
          className="w-full rounded-xl border border-[#e1dbd7] px-3 py-3"
          value={ageMin}
          onChange={(event) => setAgeMin(event.target.value)}
        />
        <input
          aria-label="Max"
          placeholder="Any"
          className="w-full rounded-xl border border-[#e1dbd7] px-3 py-3"
          value={ageMax}
          onChange={(event) => setAgeMax(event.target.value)}
        />
      </div>
      <p className="mb-4 text-xs text-[#6e6a68]">
        Leave max blank for no upper limit. Children in a household can be added if they fit the
        range.
      </p>
      {churchHasCalendar ? (
        <>
          <label className="mb-2 flex items-center gap-2 font-semibold">
            <input
              type="checkbox"
              checked={calendar}
              onChange={(event) => setCalendar(event.target.checked)}
            />
            Post to the church website calendar
          </label>
          <p className="mb-4 rounded-xl bg-[#fdf3e6] p-3 text-sm text-[#8a540a]">
            {CALENDAR_ADDRESS_WARNING}
          </p>
        </>
      ) : null}
      {admin ? (
        <div className="mb-4 rounded-2xl border border-[#e1dbd7] bg-white p-4">
          <p className="text-xs font-bold text-[#6e6a68]">Admin only</p>
          <label className="mt-2 flex items-center justify-between gap-3 font-semibold">
            Host as the church
            <input
              type="checkbox"
              checked={hostAsChurch}
              onChange={(event) => setHostAsChurch(event.target.checked)}
            />
          </label>
          <p className="mt-1 text-sm text-[#6e6a68]">The church is shown as host.</p>
        </div>
      ) : null}
      {error ? <p className="mb-3 text-sm text-red-700">{error}</p> : null}
      <Button
        className="h-[54px] w-full rounded-full"
        disabled={pending || !title.trim()}
        onClick={() => void submit()}
      >
        Post gathering
      </Button>
      <p className="mt-3 text-center text-sm text-[#6e6a68]">
        Chat opens for people who are going.
      </p>
    </div>
  );
}

function Field({
  label,
  value,
  onChange,
  placeholder,
  multiline,
  type = 'text',
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  multiline?: boolean;
  type?: string;
}) {
  const className = 'mb-3 w-full rounded-xl border border-[#e1dbd7] bg-white px-3 py-3';
  return (
    <label className="block">
      <span className="mb-1 block text-sm font-semibold">{label}</span>
      {multiline ? (
        <textarea
          aria-label={label}
          className={className}
          value={value}
          placeholder={placeholder}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : (
        <input
          aria-label={label}
          type={type}
          className={className}
          value={value}
          placeholder={placeholder}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </label>
  );
}
