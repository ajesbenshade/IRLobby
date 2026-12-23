import { SafeImage } from '@/components/SafeImage';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { useToast } from '@/hooks/use-toast';
import { fetchMemberCard } from '@/lib/directoryClient';
import { apiRequest } from '@/lib/queryClient';
import { API_ROUTE_BUILDERS } from '@shared/schema';
import { useMutation, useQuery } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { Link, useNavigate, useParams } from 'react-router-dom';

export default function UserDetailPage() {
  const { userId } = useParams<{ userId: string }>();
  const navigate = useNavigate();
  const { toast } = useToast();

  const { data, isLoading, isError, refetch, isRefetching } = useQuery({
    queryKey: ['member-card', userId ?? ''],
    enabled: Boolean(userId),
    queryFn: () => fetchMemberCard(userId as string),
  });

  const blockMutation = useMutation({
    mutationFn: async () => {
      if (!userId) {
        throw new Error('Missing user ID.');
      }
      await apiRequest('POST', API_ROUTE_BUILDERS.moderationBlock(userId));
    },
    onSuccess: () => {
      toast({
        title: 'User blocked',
        description: 'They will be filtered out of your feed.',
      });
    },
    onError: () => {
      toast({
        title: 'Unable to block user',
        description: 'Please try again.',
        variant: 'destructive',
      });
    },
  });

  if (isLoading) {
    return (
      <div className="space-y-4 px-4 py-4">
        <Skeleton className="h-6 w-32" />
        <div className="flex items-center gap-4">
          <Skeleton className="h-20 w-20 rounded-full" />
          <Skeleton className="h-5 w-40" />
        </div>
        <Skeleton className="h-24 w-full" />
      </div>
    );
  }

  if (isError) {
    return (
      <div className="space-y-4 px-4 py-4">
        <Button variant="ghost" size="sm" onClick={() => navigate(-1)}>
          <ArrowLeft className="mr-2 h-4 w-4" />
          Back
        </Button>
        <Card>
          <CardContent className="space-y-3 py-10 text-center text-sm text-muted-foreground">
            <p>We couldn&apos;t load this profile.</p>
            <Button variant="outline" onClick={() => void refetch()} disabled={isRefetching}>
              {isRefetching ? 'Trying…' : 'Try again'}
            </Button>
          </CardContent>
        </Card>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="space-y-4 px-4 py-4">
        <Button variant="ghost" size="sm" onClick={() => navigate(-1)}>
          <ArrowLeft className="mr-2 h-4 w-4" />
          Back
        </Button>
        <Card>
          <CardContent className="py-10 text-center text-sm text-muted-foreground">
            This profile isn&apos;t available to you.
          </CardContent>
        </Card>
      </div>
    );
  }

  const name = data.firstName.trim() || 'Member';
  const initials = name.charAt(0).toUpperCase();

  return (
    <div className="space-y-4 px-4 py-4">
      <Button variant="ghost" size="sm" onClick={() => navigate(-1)}>
        <ArrowLeft className="mr-2 h-4 w-4" />
        Back
      </Button>

      <div className="flex items-center gap-4">
        <SafeImage
          src={data.avatarUrl}
          alt=""
          className="h-20 w-20 rounded-full object-cover"
          fallback={
            <span className="flex h-20 w-20 items-center justify-center rounded-full bg-[#f9e8ee] text-2xl font-semibold text-[#a2033f]">
              {initials}
            </span>
          }
        />
        <h1 className="min-w-0 break-words text-2xl font-semibold tracking-tight">{name}</h1>
      </div>

      {data.visible && data.bio ? (
        <Card>
          <CardContent className="space-y-2 p-4">
            <h2 className="text-sm font-semibold">About</h2>
            <p className="break-words text-sm leading-relaxed text-muted-foreground">{data.bio}</p>
          </CardContent>
        </Card>
      ) : null}

      {data.friendship !== 'self' ? (
        <div className="flex gap-2">
          <Button asChild variant="outline" className="flex-1">
            <Link to="/app/directory">Directory</Link>
          </Button>
          <Button
            variant="outline"
            className="flex-1"
            onClick={() => blockMutation.mutate()}
            disabled={blockMutation.isPending}
          >
            {blockMutation.isPending ? 'Blocking...' : 'Block'}
          </Button>
        </div>
      ) : null}

      {data.friendship !== 'self' ? (
        <Button asChild variant="ghost" className="w-full">
          <Link
            to={`/app/moderation?userId=${encodeURIComponent(
              String(data.id),
            )}&name=${encodeURIComponent(name)}`}
          >
            Report
          </Link>
        </Button>
      ) : null}
    </div>
  );
}
